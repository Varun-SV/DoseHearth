"""Brute-force protection for sign-in.

scrypt makes each guess expensive, which slows an attacker but does not stop
one. Attempts are counted in the database rather than in process memory so a
restart, a second worker, or a container replacement cannot reset the budget.

Two independent limits apply, and the stricter one wins:

* per login name, which protects one account from a password-guessing run;
* per client address, which protects the whole household from someone spraying
  a common password across every name they can think of.

The per-name counter deliberately keys on the submitted name rather than a
resolved account, so guessing at names that do not exist is throttled too and
the response cannot be used to tell which names are real.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from dosehearth.models import LoginAttempt
from dosehearth.secrets import master_key


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def max_attempts_per_account() -> int:
    return _positive_int("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", 10)


def max_attempts_per_address() -> int:
    return _positive_int("DOSEHEARTH_LOGIN_MAX_ATTEMPTS_PER_IP", 50)


def window() -> timedelta:
    return timedelta(minutes=_positive_int("DOSEHEARTH_LOGIN_WINDOW_MINUTES", 15))


# Attempts older than this are pruned opportunistically. Kept well beyond the
# throttling window so the audit value survives longer than the counter needs.
RETENTION = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class ThrottleState:
    blocked: bool
    retry_after: timedelta | None
    reason: str | None


def normalise(login_name: str) -> str:
    # Matches Account.login_name comparison exactly: no case-folding, no
    # trimming. Every login_name that can actually be stored (setup and the
    # member-invite API both restrict it to `[A-Za-z0-9._-]+`, which excludes
    # whitespace) is already exactly what a caller must submit to match it, so
    # any transformation here risks merging two distinct real accounts into
    # one throttle identity — letting a successful sign-in to one reset the
    # other's failure history. A submitted guess that fails this exact match
    # can never be a real account either way, so nothing is lost by not
    # normalising it.
    return login_name


def _identity_key(kind: str, value: str, scope_key: str = "single-household") -> str:
    """Return a deterministic, non-reversible throttle identity.

    Login attempts deliberately sit outside tenant RLS because they must be
    consulted before authentication establishes a database tenant. Storing
    keyed digests instead of submitted names and addresses keeps that routing
    table free of readable account and network identifiers.
    """

    scope = scope_key if kind == "login" else "installation"
    payload = f"DoseHearth throttle v1\0{kind}\0{scope}\0{value}".encode()
    return hmac.new(master_key(), payload, hashlib.sha256).hexdigest()


def _failures_since(
    session: Session, column, values: set[str], since: datetime
) -> tuple[int, datetime | None]:
    row = session.execute(
        select(func.count(), func.min(LoginAttempt.occurred_at)).where(
            column.in_(values),
            LoginAttempt.successful.is_(False),
            LoginAttempt.occurred_at >= since,
        )
    ).one()
    return int(row[0] or 0), row[1]


def _last_success(session: Session, login_keys: set[str]) -> datetime | None:
    moment = session.scalar(
        select(func.max(LoginAttempt.occurred_at)).where(
            LoginAttempt.login_name.in_(login_keys),
            LoginAttempt.successful.is_(True),
        )
    )
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment


def check(
    session: Session,
    login_name: str,
    client_ip: str | None,
    *,
    scope_key: str = "single-household",
    now: datetime | None = None,
) -> ThrottleState:
    """Report whether this sign-in should be refused without checking a password."""

    moment = now or datetime.now(UTC)
    span = window()
    since = moment - span
    normalized_name = normalise(login_name)
    names = {_identity_key("login", normalized_name, scope_key)}
    if scope_key != "single-household":
        # Before multi-household routing existed, every durable attempt used
        # the installation's single-household scope. Keep those migrated rows
        # effective for their remaining window when an operator enables the
        # new deployment mode; new records still use the tenant slug and the
        # legacy key disappears naturally through retention pruning.
        names.add(_identity_key("login", normalized_name, "single-household"))

    # Failures before the most recent success do not count against the name, so
    # someone who mistypes and then signs in starts clean. Nothing is deleted:
    # the attempts stay on record for the per-address limit below, or an
    # attacker could reset their own address budget by succeeding once against
    # a single account.
    last_success = _last_success(session, names)
    account_since = max(since, last_success) if last_success else since

    account_failures, oldest_account = _failures_since(
        session, LoginAttempt.login_name, names, account_since
    )
    if account_failures >= max_attempts_per_account():
        return ThrottleState(True, _retry_after(oldest_account, span, moment), "account")

    if client_ip:
        address_failures, oldest_address = _failures_since(
            session,
            LoginAttempt.client_ip,
            {_identity_key("address", client_ip)},
            since,
        )
        if address_failures >= max_attempts_per_address():
            return ThrottleState(True, _retry_after(oldest_address, span, moment), "address")

    return ThrottleState(False, None, None)


def _retry_after(oldest: datetime | None, span: timedelta, moment: datetime) -> timedelta | None:
    """How long until the oldest counted failure falls out of the window."""

    if oldest is None:
        return span
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    remaining = (oldest + span) - moment
    return remaining if remaining > timedelta(0) else timedelta(0)


def record(
    session: Session,
    login_name: str,
    client_ip: str | None,
    *,
    successful: bool,
    scope_key: str = "single-household",
    now: datetime | None = None,
) -> None:
    session.add(
        LoginAttempt(
            login_name=_identity_key("login", normalise(login_name), scope_key),
            client_ip=_identity_key("address", client_ip) if client_ip else None,
            successful=successful,
            occurred_at=now or datetime.now(UTC),
        )
    )


def mark_recovered(
    session: Session,
    login_name: str,
    *,
    scope_key: str = "single-household",
    now: datetime | None = None,
) -> None:
    """Advance the per-name failure window as if this login just succeeded.

    Used when a manager resets a locked-out member's password. Without this,
    failures recorded before the reset keep counting until the window elapses
    on its own, so the recovery path meant to unlock the account would itself
    return 429 on the very first attempt with the new password. No client
    address is recorded — a manager's own address is irrelevant to a
    member's throttle standing, and the address-level check counts every
    failure in its window regardless of any success, so this cannot be used
    to reset an attacker's address budget.
    """

    record(
        session,
        login_name,
        None,
        successful=True,
        scope_key=scope_key,
        now=now,
    )


def prune(session: Session, *, now: datetime | None = None) -> None:
    moment = now or datetime.now(UTC)
    session.execute(delete(LoginAttempt).where(LoginAttempt.occurred_at < moment - RETENTION))
