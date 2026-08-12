from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def replace_once(path: str, old: str, new: str) -> None:
    target = ROOT / path
    text = target.read_text()
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"expected exactly one match in {path}, found {count}: {old[:80]!r}")
    target.write_text(text.replace(old, new, 1))


def write(path: str, content: str) -> None:
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)


write(
    "server/src/dosehearth/access_models.py",
    '''"""Profile-level authorization records.

Household membership answers *which household and role* an account belongs to.
These tables answer *which person profiles* a non-manager may access. Keeping
that distinction explicit prevents a household-scoped query from accidentally
becoming a family-wide data leak.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from dosehearth.db import Base, UtcDateTime


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    return datetime.now(UTC)


class AccountProfileLink(Base):
    """The one profile an account represents as itself.

    Normal members are authorized only through this link. Managers do not need
    it for access (they can administer the household), but may have one so a UI
    can identify their personal profile later.
    """

    __tablename__ = "account_profile_links"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "account_id", name="account_profile_links_household_account_key"
        ),
        UniqueConstraint(
            "household_id", "profile_id", name="account_profile_links_household_profile_key"
        ),
        Index("account_profile_links_household_idx", "household_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class ProfileAccessGrant(Base):
    """A delegated profile visible to a caregiver or guest account."""

    __tablename__ = "profile_access_grants"
    __table_args__ = (
        UniqueConstraint(
            "household_id",
            "account_id",
            "profile_id",
            name="profile_access_grants_household_account_profile_key",
        ),
        Index("profile_access_grants_household_account_idx", "household_id", "account_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
''',
)

write(
    "server/src/dosehearth/access.py",
    '''"""Central profile-level authorization policy.

Managers can administer every profile in their current household. A normal
member can see only the profile explicitly linked to that account. Caregivers
and guests see only explicitly granted profiles. Missing links/grants fail
closed.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access_models import AccountProfileLink, ProfileAccessGrant
from dosehearth.auth import Principal
from dosehearth.models import Medication, Profile, Regimen


def accessible_profile_ids(session: Session, principal: Principal) -> set[UUID] | None:
    """Return authorized profile ids, or ``None`` for manager-wide access."""

    if principal.role == "manager":
        return None
    if principal.role == "member":
        profile_id = session.scalar(
            select(AccountProfileLink.profile_id).where(
                AccountProfileLink.household_id == principal.household_id,
                AccountProfileLink.account_id == principal.account_id,
            )
        )
        return {profile_id} if profile_id is not None else set()
    return set(
        session.scalars(
            select(ProfileAccessGrant.profile_id).where(
                ProfileAccessGrant.household_id == principal.household_id,
                ProfileAccessGrant.account_id == principal.account_id,
            )
        )
    )


def require_profile_access(
    session: Session, principal: Principal, profile_id: UUID
) -> Profile:
    profile = session.scalar(
        select(Profile).where(
            Profile.id == profile_id,
            Profile.household_id == principal.household_id,
        )
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    scope = accessible_profile_ids(session, principal)
    if scope is not None and profile.id not in scope:
        # Deliberately indistinguishable from a missing profile: callers must
        # not be able to enumerate another family member's profile ids.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


def accessible_medication_ids(session: Session, principal: Principal) -> set[UUID] | None:
    if principal.role == "manager":
        return None
    profiles = accessible_profile_ids(session, principal)
    if not profiles:
        return set()
    return set(
        session.scalars(
            select(Regimen.medication_id)
            .where(
                Regimen.household_id == principal.household_id,
                Regimen.profile_id.in_(profiles),
            )
            .distinct()
        )
    )


def require_medication_access(
    session: Session, principal: Principal, medication_id: UUID
) -> Medication:
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id,
            Medication.household_id == principal.household_id,
        )
    )
    if medication is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    scope = accessible_medication_ids(session, principal)
    if scope is not None and medication.id not in scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    return medication


def require_regimen_access(
    session: Session, principal: Principal, regimen_id: UUID
) -> Regimen:
    regimen = session.scalar(
        select(Regimen).where(
            Regimen.id == regimen_id,
            Regimen.household_id == principal.household_id,
        )
    )
    if regimen is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="regimen not found")
    scope = accessible_profile_ids(session, principal)
    if scope is not None and regimen.profile_id not in scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="regimen not found")
    return regimen
''',
)

write(
    "server/src/dosehearth/routers/profile_access.py",
    '''"""Manager-controlled account-to-profile authorization."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access_models import AccountProfileLink, ProfileAccessGrant
from dosehearth.auth import RequireManager
from dosehearth.db import get_db
from dosehearth.models import Account, Membership, Profile
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["profile access"])


class ProfileLinkRequest(BaseModel):
    profile_id: UUID


class ProfileGrantRequest(BaseModel):
    profile_id: UUID


class ProfileAccessResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    role: str
    self_profile_id: UUID | None
    granted_profile_ids: list[UUID]


def _membership(session: Session, household_id: UUID, account_id: UUID) -> tuple[Account, Membership]:
    row = session.execute(
        select(Account, Membership)
        .join(Membership, Membership.account_id == Account.id)
        .where(
            Membership.household_id == household_id,
            Account.id == account_id,
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    return row


def _profile(session: Session, household_id: UUID, profile_id: UUID) -> Profile:
    profile = session.scalar(
        select(Profile).where(Profile.id == profile_id, Profile.household_id == household_id)
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


def _response(
    session: Session, account: Account, membership: Membership
) -> ProfileAccessResponse:
    self_profile_id = session.scalar(
        select(AccountProfileLink.profile_id).where(
            AccountProfileLink.household_id == membership.household_id,
            AccountProfileLink.account_id == account.id,
        )
    )
    grants = list(
        session.scalars(
            select(ProfileAccessGrant.profile_id)
            .where(
                ProfileAccessGrant.household_id == membership.household_id,
                ProfileAccessGrant.account_id == account.id,
            )
            .order_by(ProfileAccessGrant.profile_id)
        )
    )
    return ProfileAccessResponse(
        account_id=account.id,
        login_name=account.login_name,
        display_name=account.display_name,
        role=membership.role,
        self_profile_id=self_profile_id,
        granted_profile_ids=grants,
    )


@router.get("/profile-access", response_model=list[ProfileAccessResponse])
def list_profile_access(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[ProfileAccessResponse]:
    rows = session.execute(
        select(Account, Membership)
        .join(Membership, Membership.account_id == Account.id)
        .where(Membership.household_id == principal.household_id)
        .order_by(Account.display_name)
    ).all()
    return [_response(session, account, membership) for account, membership in rows]


@router.post("/members/{account_id}/profile-link", response_model=ProfileAccessResponse)
def set_self_profile(
    account_id: UUID,
    payload: ProfileLinkRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ProfileAccessResponse:
    account, membership = _membership(session, principal.household_id, account_id)
    if membership.role not in {"manager", "member"}:
        raise HTTPException(
            status_code=422,
            detail="caregiver and guest accounts use delegated profile grants, not a self-profile link",
        )
    profile = _profile(session, principal.household_id, payload.profile_id)
    claimed = session.scalar(
        select(AccountProfileLink).where(
            AccountProfileLink.household_id == principal.household_id,
            AccountProfileLink.profile_id == profile.id,
            AccountProfileLink.account_id != account.id,
        )
    )
    if claimed is not None:
        raise HTTPException(status_code=409, detail="that profile is already linked to another account")

    link = session.scalar(
        select(AccountProfileLink).where(
            AccountProfileLink.household_id == principal.household_id,
            AccountProfileLink.account_id == account.id,
        )
    )
    if link is None:
        link = AccountProfileLink(
            household_id=principal.household_id,
            account_id=account.id,
            profile_id=profile.id,
        )
        session.add(link)
    else:
        link.profile_id = profile.id
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "profile_access.self_linked",
        "account",
        account.id,
        {"profile_id": str(profile.id)},
        security_mandatory=True,
    )
    return _response(session, account, membership)


@router.post("/members/{account_id}/profile-grants", response_model=ProfileAccessResponse)
def grant_profile(
    account_id: UUID,
    payload: ProfileGrantRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ProfileAccessResponse:
    account, membership = _membership(session, principal.household_id, account_id)
    if membership.role not in {"caregiver", "guest"}:
        raise HTTPException(
            status_code=422,
            detail="delegated profile grants are only valid for caregiver and guest accounts",
        )
    profile = _profile(session, principal.household_id, payload.profile_id)
    existing = session.scalar(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == principal.household_id,
            ProfileAccessGrant.account_id == account.id,
            ProfileAccessGrant.profile_id == profile.id,
        )
    )
    if existing is None:
        session.add(
            ProfileAccessGrant(
                household_id=principal.household_id,
                account_id=account.id,
                profile_id=profile.id,
            )
        )
        session.flush()
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.granted",
            "account",
            account.id,
            {"profile_id": str(profile.id)},
            security_mandatory=True,
        )
    return _response(session, account, membership)


@router.delete(
    "/members/{account_id}/profile-grants/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_profile_grant(
    account_id: UUID,
    profile_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    _membership(session, principal.household_id, account_id)
    grant = session.scalar(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == principal.household_id,
            ProfileAccessGrant.account_id == account_id,
            ProfileAccessGrant.profile_id == profile_id,
        )
    )
    if grant is not None:
        session.delete(grant)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.revoked",
            "account",
            account_id,
            {"profile_id": str(profile_id)},
            security_mandatory=True,
        )
''',
)

write(
    "server/src/dosehearth/migrations/versions/9b4a6e0d7c21_add_profile_scoped_authorization.py",
    '''"""add profile-scoped authorization

Revision ID: 9b4a6e0d7c21
Revises: e4e0a2db01f0
Create Date: 2026-08-12 10:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db  # noqa: F401

revision: str = "9b4a6e0d7c21"
down_revision: str | None = "e4e0a2db01f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_profile_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "account_id", name="account_profile_links_household_account_key"
        ),
        sa.UniqueConstraint(
            "household_id", "profile_id", name="account_profile_links_household_profile_key"
        ),
    )
    op.create_index(
        "account_profile_links_household_idx",
        "account_profile_links",
        ["household_id"],
        unique=False,
    )

    op.create_table(
        "profile_access_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "account_id",
            "profile_id",
            name="profile_access_grants_household_account_profile_key",
        ),
    )
    op.create_index(
        "profile_access_grants_household_account_idx",
        "profile_access_grants",
        ["household_id", "account_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "profile_access_grants_household_account_idx", table_name="profile_access_grants"
    )
    op.drop_table("profile_access_grants")
    op.drop_index("account_profile_links_household_idx", table_name="account_profile_links")
    op.drop_table("account_profile_links")
''',
)

# Register the manager API.
replace_once(
    "server/src/dosehearth/api.py",
    "    members,\n    regimens,",
    "    members,\n    profile_access,\n    regimens,",
)
replace_once(
    "server/src/dosehearth/api.py",
    "app.include_router(members.router)\napp.include_router(sessions.router)",
    "app.include_router(members.router)\napp.include_router(profile_access.router)\napp.include_router(sessions.router)",
)

# Household profile and medication reads must be profile-scoped for non-managers.
replace_once(
    "server/src/dosehearth/routers/household.py",
    "from dosehearth.auth import CurrentPrincipal, RequireManager\n",
    "from dosehearth.access import accessible_medication_ids, accessible_profile_ids\nfrom dosehearth.auth import CurrentPrincipal, RequireManager\n",
)
replace_once(
    "server/src/dosehearth/routers/household.py",
    "    statement = select(Profile).where(Profile.household_id == principal.household_id)\n    if not include_archived:\n        statement = statement.where(Profile.archived_at.is_(None))\n    return list(session.scalars(statement.order_by(Profile.display_name)))",
    "    statement = select(Profile).where(Profile.household_id == principal.household_id)\n    scope = accessible_profile_ids(session, principal)\n    if scope is not None:\n        if not scope:\n            return []\n        statement = statement.where(Profile.id.in_(scope))\n    if not include_archived:\n        statement = statement.where(Profile.archived_at.is_(None))\n    return list(session.scalars(statement.order_by(Profile.display_name)))",
)
replace_once(
    "server/src/dosehearth/routers/household.py",
    "    return list(\n        session.scalars(\n            select(Medication)\n            .where(Medication.household_id == principal.household_id)\n            .order_by(Medication.exact_wording)\n        )\n    )",
    "    statement = select(Medication).where(Medication.household_id == principal.household_id)\n    scope = accessible_medication_ids(session, principal)\n    if scope is not None:\n        if not scope:\n            return []\n        statement = statement.where(Medication.id.in_(scope))\n    return list(session.scalars(statement.order_by(Medication.exact_wording)))",
)

# Regimen reads.
replace_once(
    "server/src/dosehearth/routers/regimens.py",
    "from dosehearth.auth import CurrentPrincipal, RequireManager\n",
    "from dosehearth.access import accessible_profile_ids, require_profile_access\nfrom dosehearth.auth import CurrentPrincipal, RequireManager\n",
)
replace_once(
    "server/src/dosehearth/routers/regimens.py",
    "    statement = select(Regimen).where(Regimen.household_id == principal.household_id)\n    if profile_id is not None:\n        statement = statement.where(Regimen.profile_id == profile_id)\n    if not include_stopped:",
    "    statement = select(Regimen).where(Regimen.household_id == principal.household_id)\n    if profile_id is not None:\n        require_profile_access(session, principal, profile_id)\n        statement = statement.where(Regimen.profile_id == profile_id)\n    else:\n        scope = accessible_profile_ids(session, principal)\n        if scope is not None:\n            if not scope:\n                return []\n            statement = statement.where(Regimen.profile_id.in_(scope))\n    if not include_stopped:",
)

# Dose logging, history, and PRN checks.
replace_once(
    "server/src/dosehearth/routers/doses.py",
    "from dosehearth.auth import CurrentPrincipal, RequireCaregiver\n",
    "from dosehearth.access import accessible_profile_ids, require_profile_access, require_regimen_access\nfrom dosehearth.auth import CurrentPrincipal, RequireCaregiver\n",
)
replace_once(
    "server/src/dosehearth/routers/doses.py",
    "from dosehearth.routers.regimens import get_regimen\n",
    "",
)
replace_once(
    "server/src/dosehearth/routers/doses.py",
    "    regimen = get_regimen(session, principal.household_id, payload.regimen_id)",
    "    regimen = require_regimen_access(session, principal, payload.regimen_id)",
)
replace_once(
    "server/src/dosehearth/routers/doses.py",
    "    statement = select(DoseEvent).where(DoseEvent.household_id == principal.household_id)\n    if profile_id is not None:\n        statement = statement.where(DoseEvent.profile_id == profile_id)",
    "    statement = select(DoseEvent).where(DoseEvent.household_id == principal.household_id)\n    if profile_id is not None:\n        require_profile_access(session, principal, profile_id)\n        statement = statement.where(DoseEvent.profile_id == profile_id)\n    else:\n        scope = accessible_profile_ids(session, principal)\n        if scope is not None:\n            if not scope:\n                return []\n            statement = statement.where(DoseEvent.profile_id.in_(scope))",
)
replace_once(
    "server/src/dosehearth/routers/doses.py",
    "    regimen = get_regimen(session, principal.household_id, regimen_id)",
    "    regimen = require_regimen_access(session, principal, regimen_id)",
)

# Schedule projection accepts an authorized set of profiles.
replace_once(
    "server/src/dosehearth/routers/schedule.py",
    "from dosehearth.auth import CurrentPrincipal\n",
    "from dosehearth.access import accessible_profile_ids, require_profile_access\nfrom dosehearth.auth import CurrentPrincipal\n",
)
replace_once(
    "server/src/dosehearth/routers/schedule.py",
    "        scheduled = build_schedule(\n            session,\n            principal.household_id,\n            window_start,\n            window_end,\n            profile_id=profile_id,\n        )",
    "        if profile_id is not None:\n            require_profile_access(session, principal, profile_id)\n            scope = None\n        else:\n            scope = accessible_profile_ids(session, principal)\n        scheduled = build_schedule(\n            session,\n            principal.household_id,\n            window_start,\n            window_end,\n            profile_id=profile_id,\n            profile_ids=scope,\n        )",
)
replace_once(
    "server/src/dosehearth/routers/schedule.py",
    "        scheduled = build_schedule(\n            session,\n            principal.household_id,\n            now - timedelta(hours=12),\n            now + timedelta(hours=24),\n            profile_id=profile_id,\n            now=now,\n        )",
    "        if profile_id is not None:\n            require_profile_access(session, principal, profile_id)\n            scope = None\n        else:\n            scope = accessible_profile_ids(session, principal)\n        scheduled = build_schedule(\n            session,\n            principal.household_id,\n            now - timedelta(hours=12),\n            now + timedelta(hours=24),\n            profile_id=profile_id,\n            profile_ids=scope,\n            now=now,\n        )",
)

# Inventory visibility follows medications used by accessible profiles.
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "from dosehearth.auth import CurrentPrincipal, RequireMember\n",
    "from dosehearth.access import (\n    accessible_medication_ids,\n    accessible_profile_ids,\n    require_medication_access,\n)\nfrom dosehearth.auth import CurrentPrincipal, RequireMember\n",
)
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "from dosehearth.routers.household import get_medication\n",
    "",
)
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "    statement = select(StockLot).where(StockLot.household_id == principal.household_id)\n    if medication_id is not None:\n        statement = statement.where(StockLot.medication_id == medication_id)",
    "    statement = select(StockLot).where(StockLot.household_id == principal.household_id)\n    if medication_id is not None:\n        require_medication_access(session, principal, medication_id)\n        statement = statement.where(StockLot.medication_id == medication_id)\n    else:\n        scope = accessible_medication_ids(session, principal)\n        if scope is not None:\n            if not scope:\n                return []\n            statement = statement.where(StockLot.medication_id.in_(scope))",
)
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "    get_medication(session, principal.household_id, payload.medication_id)",
    "    require_medication_access(session, principal, payload.medication_id)",
)
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "    if lot is None:\n        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=\"stock lot not found\")\n\n    new_quantity = lot.quantity + payload.quantity_delta",
    "    if lot is None:\n        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=\"stock lot not found\")\n    require_medication_access(session, principal, lot.medication_id)\n\n    new_quantity = lot.quantity + payload.quantity_delta",
)
replace_once(
    "server/src/dosehearth/routers/inventory.py",
    "    medication = get_medication(session, principal.household_id, medication_id)\n    try:\n        result = forecast_medication(\n            session,\n            principal.household_id,\n            medication,\n            expiry_warning_days=expiry_warning_days,\n        )",
    "    medication = require_medication_access(session, principal, medication_id)\n    try:\n        result = forecast_medication(\n            session,\n            principal.household_id,\n            medication,\n            expiry_warning_days=expiry_warning_days,\n            profile_ids=accessible_profile_ids(session, principal),\n        )",
)

# Scope schedule and forecast services without duplicating domain logic.
replace_once(
    "server/src/dosehearth/services.py",
    "    profile_id: UUID | None = None,\n    now: datetime | None = None,",
    "    profile_id: UUID | None = None,\n    profile_ids: set[UUID] | None = None,\n    now: datetime | None = None,",
)
replace_once(
    "server/src/dosehearth/services.py",
    "    if profile_id is not None:\n        statement = statement.where(Regimen.profile_id == profile_id)\n    regimens = list(session.scalars(statement))",
    "    if profile_id is not None:\n        statement = statement.where(Regimen.profile_id == profile_id)\n    if profile_ids is not None:\n        if not profile_ids:\n            return []\n        statement = statement.where(Regimen.profile_id.in_(profile_ids))\n    regimens = list(session.scalars(statement))",
)
replace_once(
    "server/src/dosehearth/services.py",
    "def projected_daily_use(session: Session, household_id: UUID, medication_id: UUID) -> Decimal:",
    "def projected_daily_use(\n    session: Session,\n    household_id: UUID,\n    medication_id: UUID,\n    *,\n    profile_ids: set[UUID] | None = None,\n) -> Decimal:",
)
replace_once(
    "server/src/dosehearth/services.py",
    "    regimens = list(\n        session.scalars(\n            select(Regimen).where(\n                Regimen.household_id == household_id,\n                Regimen.medication_id == medication_id,\n                Regimen.status == \"active\",\n            )\n        )\n    )",
    "    statement = select(Regimen).where(\n        Regimen.household_id == household_id,\n        Regimen.medication_id == medication_id,\n        Regimen.status == \"active\",\n    )\n    if profile_ids is not None:\n        if not profile_ids:\n            return Decimal(0)\n        statement = statement.where(Regimen.profile_id.in_(profile_ids))\n    regimens = list(session.scalars(statement))",
)
replace_once(
    "server/src/dosehearth/services.py",
    "    expiry_warning_days: int = 30,\n    as_of: datetime | None = None,",
    "    expiry_warning_days: int = 30,\n    as_of: datetime | None = None,\n    profile_ids: set[UUID] | None = None,",
)
replace_once(
    "server/src/dosehearth/services.py",
    "    daily = projected_daily_use(session, household_id, medication.id)",
    "    daily = projected_daily_use(\n        session, household_id, medication.id, profile_ids=profile_ids\n    )",
)

# Keep optional PostgreSQL RLS hardening in sync with the new household tables.
replace_once(
    "db/postgres-rls.sql",
    "    'profiles', 'memberships', 'auth_sessions', 'medications', 'regimens',\n    'stock_lots', 'dose_events', 'inventory_transactions', 'audit_events'",
    "    'profiles', 'memberships', 'auth_sessions', 'account_profile_links',\n    'profile_access_grants', 'medications', 'regimens', 'stock_lots',\n    'dose_events', 'inventory_transactions', 'audit_events'",
)

write(
    "server/tests/test_profile_access.py",
    '''"""Profile-level privacy boundaries for household roles."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

STRONG = "a-sufficiently-long-password"
OWN = "another-sufficiently-long-one"


def _invite(client: TestClient, manager: dict[str, str], name: str, role: str):
    response = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": name,
            "display_name": name.title(),
            "role": role,
            "initial_password": STRONG,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _activate(client: TestClient, name: str) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login", json={"login_name": name, "password": STRONG}
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": STRONG, "new_password": OWN},
    )
    assert changed.status_code == 204, changed.text
    login = client.post(
        "/api/v1/auth/login", json={"login_name": name, "password": OWN}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _profile(client: TestClient, manager: dict[str, str], name: str) -> dict:
    response = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": name, "profile_type": "adult", "timezone": "Asia/Kolkata"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _medication(client: TestClient, manager: dict[str, str], wording: str) -> dict:
    response = client.post(
        "/api/v1/medications",
        headers=manager,
        json={"exact_wording": wording, "canonical_unit": "tablet"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _regimen(client: TestClient, manager: dict[str, str], profile: dict, medication: dict) -> dict:
    response = client.post(
        "/api/v1/regimens",
        headers=manager,
        json={
            "profile_id": profile["id"],
            "medication_id": medication["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _lot(client: TestClient, manager: dict[str, str], medication: dict) -> dict:
    response = client.post(
        "/api/v1/inventory/lots",
        headers=manager,
        json={
            "medication_id": medication["id"],
            "quantity": "20",
            "canonical_unit": "tablet",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _two_people(client: TestClient, manager: dict[str, str]):
    amma = _profile(client, manager, "Amma")
    appa = _profile(client, manager, "Appa")
    amma_med = _medication(client, manager, "Amma medicine")
    appa_med = _medication(client, manager, "Appa medicine")
    amma_regimen = _regimen(client, manager, amma, amma_med)
    appa_regimen = _regimen(client, manager, appa, appa_med)
    amma_lot = _lot(client, manager, amma_med)
    appa_lot = _lot(client, manager, appa_med)
    return amma, appa, amma_med, appa_med, amma_regimen, appa_regimen, amma_lot, appa_lot


def test_unlinked_member_fails_closed(client: TestClient, manager: dict[str, str]) -> None:
    _two_people(client, manager)
    _invite(client, manager, "member", "member")
    member = _activate(client, "member")
    assert client.get("/api/v1/profiles", headers=member).json() == []
    assert client.get("/api/v1/regimens", headers=member).json() == []
    assert client.get("/api/v1/medications", headers=member).json() == []
    assert client.get("/api/v1/inventory/lots", headers=member).json() == []


def test_member_sees_only_its_linked_profile(client: TestClient, manager: dict[str, str]) -> None:
    amma, appa, amma_med, appa_med, amma_regimen, _, amma_lot, _ = _two_people(client, manager)
    account = _invite(client, manager, "amma-user", "member")
    linked = client.post(
        f"/api/v1/members/{account['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    assert linked.status_code == 200, linked.text
    member = _activate(client, "amma-user")

    profiles = client.get("/api/v1/profiles", headers=member).json()
    assert [item["id"] for item in profiles] == [amma["id"]]
    assert client.get(
        "/api/v1/schedule/today", headers=member, params={"profile_id": appa["id"]}
    ).status_code == 404

    regimens = client.get("/api/v1/regimens", headers=member).json()
    assert {item["id"] for item in regimens} == {amma_regimen["id"]}
    medications = client.get("/api/v1/medications", headers=member).json()
    assert {item["id"] for item in medications} == {amma_med["id"]}
    lots = client.get("/api/v1/inventory/lots", headers=member).json()
    assert {item["id"] for item in lots} == {amma_lot["id"]}
    assert client.get(
        f"/api/v1/inventory/forecast/{appa_med['id']}", headers=member
    ).status_code == 404


def test_profile_cannot_be_self_linked_to_two_accounts(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma = _profile(client, manager, "Amma")
    first = _invite(client, manager, "first", "member")
    second = _invite(client, manager, "second", "member")
    assert client.post(
        f"/api/v1/members/{first['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/members/{second['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    ).status_code == 409


def test_caregiver_sees_only_explicit_grants(client: TestClient, manager: dict[str, str]) -> None:
    amma, appa, _, _, amma_regimen, appa_regimen, _, _ = _two_people(client, manager)
    account = _invite(client, manager, "care", "caregiver")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    assert granted.status_code == 200, granted.text
    caregiver = _activate(client, "care")
    assert {item["id"] for item in client.get("/api/v1/profiles", headers=caregiver).json()} == {
        amma["id"]
    }
    assert client.get(
        f"/api/v1/doses/prn-check/{appa_regimen['id']}", headers=caregiver
    ).status_code == 404
    # The accessible regimen reaches the endpoint (it is fixed, so the result
    # is a domain validation error rather than an authorization 404).
    assert client.get(
        f"/api/v1/doses/prn-check/{amma_regimen['id']}", headers=caregiver
    ).status_code == 422


def test_guest_is_read_only_even_when_profile_is_granted(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma, _, _, _, amma_regimen, _, _, _ = _two_people(client, manager)
    account = _invite(client, manager, "guest", "guest")
    assert client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": amma["id"]},
    ).status_code == 200
    guest = _activate(client, "guest")
    assert len(client.get("/api/v1/profiles", headers=guest).json()) == 1
    response = client.post(
        "/api/v1/doses",
        headers=guest,
        json={
            "regimen_id": amma_regimen["id"],
            "occurrence_id": "00000000-0000-0000-0000-000000000001",
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": "00000000-0000-0000-0000-000000000002",
            "device_sequence": 1,
        },
    )
    assert response.status_code == 403


def test_manager_can_review_all_profile_access_assignments(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma = _profile(client, manager, "Amma")
    member = _invite(client, manager, "member", "member")
    client.post(
        f"/api/v1/members/{member['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    rows = client.get("/api/v1/profile-access", headers=manager)
    assert rows.status_code == 200, rows.text
    by_account = {item["account_id"]: item for item in rows.json()}
    assert by_account[member["account_id"]]["self_profile_id"] == amma["id"]
''',
)

print("profile-scoped authorization patch prepared")
