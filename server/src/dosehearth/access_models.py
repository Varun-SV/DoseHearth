"""Profile-level authorization records.

Household membership answers *which household and role* an account belongs to.
These tables answer *which person profiles* a non-manager may access. Keeping
that distinction explicit prevents a household-scoped query from accidentally
becoming a family-wide data leak.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON as SaJSON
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
    actions: Mapped[list[str]] = mapped_column(SaJSON, nullable=False, default=list)
    record_categories: Mapped[list[str]] = mapped_column(
        SaJSON, nullable=False, default=list
    )
    valid_from: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    def is_current(self, at: datetime | None = None) -> bool:
        moment = at or _now()
        return (
            self.revoked_at is None
            and self.valid_from <= moment
            and (self.expires_at is None or self.expires_at > moment)
        )
