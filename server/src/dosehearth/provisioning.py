"""Transactional household provisioning shared by setup and operator tools."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.db import set_household_context
from dosehearth.models import Account, Household, Membership, Profile, TenantDirectory
from dosehearth.security import hash_password
from dosehearth.services import record_audit


class ProvisioningError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ProvisionedHousehold:
    household_id: UUID
    household_slug: str
    manager_account_id: UUID


def household_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if len(cleaned) < 3:
        cleaned = f"home-{cleaned or 'household'}"
    return cleaned[:64].rstrip("-")


def provision_household(
    session: Session,
    *,
    household_name: str,
    slug: str | None,
    default_timezone: str,
    manager_login_name: str,
    manager_display_name: str,
    manager_password: str,
    require_password_change: bool,
) -> ProvisionedHousehold:
    """Create one isolated tenant and its initial manager atomically.

    The caller owns the surrounding transaction. On PostgreSQL this function
    can be invoked through the migration/provisioning role, which bypasses RLS
    only for this supervised operation. Normal HTTP setup remains available
    solely for an entirely empty installation.
    """

    household_id = uuid4()
    resolved_slug = slug or household_slug(household_name)
    if session.scalar(select(TenantDirectory).where(TenantDirectory.slug == resolved_slug)):
        raise ProvisioningError("that household identifier is already used")

    set_household_context(session, household_id)
    household = Household(
        id=household_id,
        slug=resolved_slug,
        name=household_name,
        default_timezone=default_timezone,
    )
    session.add(household)
    session.flush()
    session.add(TenantDirectory(household_id=household.id, slug=household.slug))

    account = Account(
        household_id=household.id,
        login_name=manager_login_name,
        display_name=manager_display_name,
        password_hash=hash_password(manager_password),
        password_reset_required=require_password_change,
    )
    session.add(account)
    session.flush()
    session.add(
        Membership(
            household_id=household.id,
            account_id=account.id,
            role="manager",
        )
    )
    session.add(
        Profile(
            household_id=household.id,
            profile_type="adult",
            display_name=manager_display_name,
            timezone=default_timezone,
        )
    )
    session.flush()
    record_audit(
        session,
        household.id,
        account.id,
        "household.created",
        "household",
        household.id,
        {"provisioning_source": "operator" if require_password_change else "first_run"},
        security_mandatory=True,
    )
    return ProvisionedHousehold(
        household_id=household.id,
        household_slug=household.slug,
        manager_account_id=account.id,
    )
