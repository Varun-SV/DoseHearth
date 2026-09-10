"""ORM models for the DoseHearth household server.

These mirror the executable Alembic schema for SQLite and PostgreSQL. The
PostgreSQL migration also installs row-level-security policies that enforce
household isolation independently of request filtering.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON as SaJSON
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from dosehearth.db import Base, ExactDecimal, UtcDateTime
from dosehearth.secrets import EncryptedText

PROFILE_TYPES = ("adult", "child", "dependent_adult", "pet")
ROLES = ("manager", "member", "caregiver", "guest")
REGIMEN_STATUSES = ("active", "stopped")
DOSE_ACTIONS = ("taken", "skipped", "refused", "held", "vomited", "missed", "other")
REMINDER_INTERACTIONS = ("shown", "dismissed", "snoozed", "re_alerted")
REMINDER_STATUSES = (
    "pending",
    "due",
    "snoozed",
    "escalation_due",
    "notified",
    "acknowledged",
    "resolved",
)
CAREGIVER_ALERT_STATUSES = ("open", "acknowledged", "resolved")
NOTIFICATION_CHANNELS = ("push", "smtp", "webhook")
NOTIFICATION_DELIVERY_STATUSES = ("pending", "delivered", "failed", "cancelled")
PUSH_PLATFORMS = ("android", "ios")
PUSH_RELAY_MODES = ("disabled", "self_hosted", "hosted_opaque")
INVENTORY_RECONCILIATION_STATUSES = (
    "not_required",
    "applied",
    "needs_stock_reconciliation",
    "conversion_error",
    "compensated",
    "compensation_error",
    "manually_reconciled",
)
TRANSACTION_TYPES = ("purchase", "consume", "adjust", "discard", "expire", "correction")
DOCUMENT_TYPES = (
    "prescription",
    "packaging_label",
    "discharge_instruction",
    "lab_report",
    "general_record",
    "other",
)
DOCUMENT_STATUSES = (
    "uploaded",
    "processing",
    "needs_review",
    "reviewed",
    "rejected",
    "failed",
)
OCR_RUN_STATUSES = ("pending", "running", "succeeded", "failed")
EXTRACTED_FIELD_STATUSES = ("pending", "confirmed", "corrected", "rejected")
PRESCRIPTION_VERSION_STATUSES = ("draft", "approved", "activated", "rejected")
BACKUP_RUN_STATUSES = ("running", "succeeded", "failed")
BACKUP_RUN_KINDS = ("manual", "scheduled", "pre_upgrade", "restore_verification")
OPERATIONAL_ALERT_STATUSES = ("open", "acknowledged", "resolved")
SHARE_GRANT_STATUSES = ("active", "revoked", "expired")
INTEROP_IMPORT_STATUSES = ("needs_review", "reviewed", "activated", "rejected")


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    return datetime.now(UTC)


class Household(Base):
    __tablename__ = "households"
    __table_args__ = (UniqueConstraint("slug", name="households_slug_key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    default_locale: Mapped[str] = mapped_column(Text, nullable=False, default="en")
    default_timezone: Mapped[str] = mapped_column(Text, nullable=False, default="UTC")
    push_relay_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    reminders_advanced_through: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    profiles: Mapped[list[Profile]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )


class TenantDirectory(Base):
    """Non-sensitive slug lookup used before a PostgreSQL RLS context exists."""

    __tablename__ = "tenant_directory"
    __table_args__ = (UniqueConstraint("slug", name="tenant_directory_slug_key"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("household_id", "login_name", name="accounts_household_login_name_key"),
        Index("accounts_household_idx", "household_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    login_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Set when a manager creates or resets an account. The holder can sign in
    # but may do nothing else until they choose their own password, so a
    # manager-chosen secret is never a lasting credential.
    password_reset_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    memberships: Mapped[list[Membership]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )

    @property
    def is_active(self) -> bool:
        return self.disabled_at is None


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("household_id", "account_id", name="memberships_household_account_key"),
        CheckConstraint(
            "role IN ('manager', 'member', 'caregiver', 'guest')", name="memberships_role_check"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    account: Mapped[Account] = relationship(back_populates="memberships")

    def is_current(self, at: datetime | None = None) -> bool:
        """Caregiver access is time-limited by design; an expired grant is
        treated as no access at all."""

        moment = at or _now()
        return self.expires_at is None or self.expires_at > moment


class AuthSession(Base):
    """An opaque bearer session.

    Only the SHA-256 of the token is stored, so a database copy cannot be
    replayed against a running server.
    """

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    # Browser sessions authenticate with an HttpOnly cookie. A separate
    # synchronizer token protects unsafe cookie-authenticated requests from
    # cross-site request forgery; bearer/mobile sessions leave this null.
    csrf_token_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Shown when listing sessions, so someone can recognise which device to
    # revoke. Client-supplied and untrusted; treated as a display label only.
    client_label: Mapped[str | None] = mapped_column(String(120))
    last_used_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    def is_usable(self, at: datetime | None = None) -> bool:
        moment = at or _now()
        return self.revoked_at is None and self.expires_at > moment


class SessionTokenDirectory(Base):
    """Opaque session-token routing outside RLS; carries no account details."""

    __tablename__ = "session_token_directory"
    __table_args__ = (
        UniqueConstraint("auth_session_id", name="session_token_directory_auth_session_key"),
    )

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    auth_session_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class LoginAttempt(Base):
    """A durable record of sign-in attempts, used to throttle brute force.

    Kept in the database rather than in process memory so that a restart, or a
    second worker, cannot reset an attacker's budget.
    """

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("login_attempts_login_name_idx", "login_name", "occurred_at"),
        Index("login_attempts_client_ip_idx", "client_ip", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    # These columns contain keyed SHA-256 identities, never the submitted
    # login name or network address. They remain outside RLS so the throttle
    # can run before a request has established its household context.
    login_name: Mapped[str] = mapped_column(String(255), nullable=False)
    client_ip: Mapped[str | None] = mapped_column(String(64))
    successful: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint(
            "profile_type IN ('adult', 'child', 'dependent_adult', 'pet')",
            name="profiles_type_check",
        ),
        Index("profiles_household_idx", "household_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_type: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str | None] = mapped_column(Text)
    locale: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    household: Mapped[Household] = relationship(back_populates="profiles")


class Medication(Base):
    __tablename__ = "medications"
    __table_args__ = (Index("medications_household_idx", "household_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    # Recorded exactly as written on the prescription or package. DoseHearth
    # never normalizes this into a clinical identity.
    exact_wording: Mapped[str] = mapped_column(Text, nullable=False)
    active_ingredient: Mapped[str | None] = mapped_column(Text)
    strength_value: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    strength_unit: Mapped[str | None] = mapped_column(Text)
    dose_form: Mapped[str | None] = mapped_column(Text)
    canonical_unit: Mapped[str] = mapped_column(Text, nullable=False, default="unit")
    # Packaging conversions, e.g. 1 strip -> 10 tablets. Consumed by
    # dosehearth.domain.inventory.ConversionGraph.
    unit_conversions: Mapped[list[dict[str, Any]]] = mapped_column(
        SaJSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class Regimen(Base):
    """An active medication schedule for one profile.

    ``schedule_rule`` holds the serialized rule consumed by
    ``dosehearth.domain.scheduling``. A regimen is never silently replaced: a
    new one supersedes an old one only through an explicit stop, which records
    ``stopped_at`` and leaves the history intact.
    """

    __tablename__ = "regimens"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'stopped')", name="regimens_status_check"),
        CheckConstraint(
            "timezone_behavior IN ('home', 'travel_local', 'elapsed')",
            name="regimens_tz_behavior_check",
        ),
        Index("regimens_household_profile_idx", "household_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    medication_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medications.id"), nullable=False)
    prescription_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("prescription_versions.id")
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    instructions_as_written: Mapped[str | None] = mapped_column(Text)
    schedule_rule: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False)
    # Reminder delivery is administrative policy entered by the household,
    # not a clinical recommendation. Keeping it with the immutable regimen
    # version makes a historical escalation explainable.
    reminder_policy: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False, default=dict)
    # None means every DoseResolution value is permitted, matching the
    # historical behavior before this restriction existed.
    allowed_actions: Mapped[list[str] | None] = mapped_column(SaJSON)
    home_timezone: Mapped[str] = mapped_column(Text, nullable=False)
    timezone_behavior: Mapped[str] = mapped_column(String(32), nullable=False, default="home")
    dose_quantity: Mapped[Decimal] = mapped_column(ExactDecimal, nullable=False)
    dose_unit: Mapped[str] = mapped_column(Text, nullable=False)
    start_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    stopped_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    stopped_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    profile: Mapped[Profile] = relationship()
    medication: Mapped[Medication] = relationship()

    def is_active_at(self, moment: datetime) -> bool:
        if self.status != "active" or self.stopped_at is not None:
            return False
        if moment < self.start_at:
            return False
        return self.end_at is None or moment < self.end_at


class RoutineAnchor(Base):
    """A profile's planned meal/bedtime/custom routine time."""

    __tablename__ = "routine_anchors"
    __table_args__ = (Index("routine_anchors_household_profile_idx", "household_id", "profile_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    default_local_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )


class RoutineAnchorOverride(Base):
    """A dated planned time, or ``None`` to cancel that day's anchor."""

    __tablename__ = "routine_anchor_overrides"
    __table_args__ = (
        UniqueConstraint(
            "household_id",
            "routine_anchor_id",
            "local_date",
            name="routine_anchor_overrides_date_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    routine_anchor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("routine_anchors.id", ondelete="CASCADE"), nullable=False
    )
    local_date: Mapped[date] = mapped_column(Date, nullable=False)
    local_time: Mapped[time | None] = mapped_column(Time(timezone=False))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class RoutineEvent(Base):
    """An actual meal/bedtime/custom event, separate from its planned time."""

    __tablename__ = "routine_events"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "device_id", "device_sequence", name="routine_events_device_seq_key"
        ),
        Index(
            "routine_events_household_profile_time_idx",
            "household_id",
            "profile_id",
            "occurred_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    routine_anchor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("routine_anchors.id"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    device_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class TravelContext(Base):
    """A verified profile timezone for an explicit effective interval."""

    __tablename__ = "travel_contexts"
    __table_args__ = (
        CheckConstraint(
            "effective_until IS NULL OR effective_until > effective_from",
            name="travel_contexts_effective_range_check",
        ),
        Index(
            "travel_contexts_household_profile_time_idx",
            "household_id",
            "profile_id",
            "effective_from",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    effective_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    verified_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class StockLot(Base):
    __tablename__ = "stock_lots"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="stock_lots_quantity_check"),
        Index("stock_lots_household_medication_idx", "household_id", "medication_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    medication_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medications.id"), nullable=False)
    canonical_unit: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(ExactDecimal, nullable=False)
    batch_number: Mapped[str | None] = mapped_column(Text)
    expires_on: Mapped[date | None] = mapped_column(Date)
    acquired_on: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)

    __mapper_args__ = {"version_id_col": version}


class DoseEvent(Base):
    """A recorded dose action.

    ``(household_id, device_id, device_sequence)`` is unique so that an offline
    client replaying its outbox cannot double-log a dose, and therefore cannot
    double-decrement stock.
    """

    __tablename__ = "dose_events"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "device_id", "device_sequence", name="dose_events_device_seq_key"
        ),
        CheckConstraint(
            "action IN ('taken', 'skipped', 'refused', 'held', 'vomited', 'missed', 'other')",
            name="dose_events_action_check",
        ),
        CheckConstraint(
            "occurrence_kind IN ('scheduled', 'prn')", name="dose_events_occurrence_kind_check"
        ),
        CheckConstraint(
            "inventory_status IN ('not_required', 'applied', "
            "'needs_stock_reconciliation', 'conversion_error', 'compensated', "
            "'compensation_error', 'manually_reconciled')",
            name="dose_events_inventory_status_check",
        ),
        UniqueConstraint(
            "household_id", "occurrence_id", "revision", name="dose_events_occurrence_revision_key"
        ),
        Index("dose_events_household_occurrence_idx", "household_id", "occurrence_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    regimen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regimens.id"), nullable=False)
    occurrence_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    occurrence_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    rule_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    dose_variant_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    nominal_slot: Mapped[str | None] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dose_events.id"))
    inventory_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default="not_required"
    )
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    device_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class OccurrenceState(Base):
    """The authoritative current resolution for one logical occurrence."""

    __tablename__ = "occurrence_states"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "occurrence_id", name="occurrence_states_household_occurrence_key"
        ),
        Index("occurrence_states_household_attention_idx", "household_id", "inventory_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    regimen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regimens.id"), nullable=False)
    occurrence_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    current_event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dose_events.id"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    inventory_status: Mapped[str] = mapped_column(String(48), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )


class ReminderInteraction(Base):
    """A device-side reminder action, separate from dose resolution.

    Snoozing or dismissing a notification never says what happened to the
    medicine. Device identity and sequence provide the same durable retry
    contract as dose events.
    """

    __tablename__ = "reminder_interactions"
    __table_args__ = (
        UniqueConstraint(
            "household_id",
            "device_id",
            "device_sequence",
            name="reminder_interactions_device_seq_key",
        ),
        CheckConstraint(
            "interaction IN ('shown', 'dismissed', 'snoozed', 're_alerted')",
            name="reminder_interactions_kind_check",
        ),
        Index(
            "reminder_interactions_household_occurrence_idx",
            "household_id",
            "occurrence_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    regimen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regimens.id"), nullable=False)
    occurrence_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    interaction: Mapped[str] = mapped_column(String(32), nullable=False)
    snooze_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    device_sequence: Mapped[int] = mapped_column(Integer, nullable=False)


class ReminderState(Base):
    """Authoritative reminder/escalation state for one occurrence."""

    __tablename__ = "reminder_states"
    __table_args__ = (
        UniqueConstraint("household_id", "occurrence_id", name="reminder_states_occurrence_key"),
        CheckConstraint(
            "status IN ('pending', 'due', 'snoozed', 'escalation_due', "
            "'notified', 'acknowledged', 'resolved')",
            name="reminder_states_status_check",
        ),
        Index("reminder_states_household_status_idx", "household_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    regimen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regimens.id"), nullable=False)
    occurrence_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    re_alert_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_alert_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    snoozed_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_interaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reminder_interactions.id")
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )


class CaregiverAlert(Base):
    """Durable Attention-inbox item for an unresolved overdue dose."""

    __tablename__ = "caregiver_alerts"
    __table_args__ = (
        UniqueConstraint("household_id", "occurrence_id", name="caregiver_alerts_occurrence_key"),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name="caregiver_alerts_status_check",
        ),
        Index("caregiver_alerts_household_status_idx", "household_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), nullable=False)
    regimen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("regimens.id"), nullable=False)
    occurrence_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    reason: Mapped[str] = mapped_column(String(64), nullable=False, default="unresolved_overdue")
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )

    profile: Mapped[Profile] = relationship()
    regimen: Mapped[Regimen] = relationship()


class PushSubscription(Base):
    """Opaque relay handle for one signed-in mobile installation."""

    __tablename__ = "push_subscriptions"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "account_id", "device_id", name="push_subscriptions_device_key"
        ),
        CheckConstraint("platform IN ('android', 'ios')", name="push_subscriptions_platform_check"),
        Index("push_subscriptions_household_idx", "household_id"),
        Index("push_subscriptions_auth_session_idx", "auth_session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    # A provider token is authority delegated by one signed-in device. Keep
    # that authority bounded by the login session that performed the relay
    # exchange; legacy rows are nullable only so the migration can fail them
    # closed and require registration again.
    auth_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("auth_sessions.id", ondelete="CASCADE")
    )
    device_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    opaque_handle: Mapped[str] = mapped_column(String(512), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )


class NotificationSettings(Base):
    """Household-owned adapters for push, SMTP, and generic webhooks."""

    __tablename__ = "notification_settings"
    __table_args__ = (
        CheckConstraint(
            "relay_mode IN ('disabled', 'self_hosted', 'hosted_opaque')",
            name="notification_settings_relay_mode_check",
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )
    relay_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="disabled")
    relay_url: Mapped[str | None] = mapped_column(Text)
    relay_token: Mapped[str | None] = mapped_column(EncryptedText)
    smtp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    smtp_host: Mapped[str | None] = mapped_column(String(255))
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    smtp_security: Mapped[str] = mapped_column(String(16), nullable=False, default="starttls")
    smtp_username: Mapped[str | None] = mapped_column(Text)
    smtp_password: Mapped[str | None] = mapped_column(EncryptedText)
    smtp_from_address: Mapped[str | None] = mapped_column(String(320))
    smtp_recipients: Mapped[list[str]] = mapped_column(SaJSON, nullable=False, default=list)
    webhook_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    webhook_url: Mapped[str | None] = mapped_column(Text)
    webhook_secret: Mapped[str | None] = mapped_column(EncryptedText)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class NotificationDelivery(Base):
    """Retryable delivery record. Its payload is intentionally opaque."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "alert_id", "channel", "recipient_key", name="notification_deliveries_target_key"
        ),
        CheckConstraint(
            "channel IN ('push', 'smtp', 'webhook')",
            name="notification_deliveries_channel_check",
        ),
        CheckConstraint(
            "status IN ('pending', 'delivered', 'failed', 'cancelled')",
            name="notification_deliveries_status_check",
        ),
        Index("notification_deliveries_pending_idx", "status", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    alert_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("caregiver_alerts.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient_key: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    delivered_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class InventoryTransaction(Base):
    __tablename__ = "inventory_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN "
            "('purchase', 'consume', 'adjust', 'discard', 'expire', 'correction')",
            name="inventory_transactions_type_check",
        ),
        Index("inventory_transactions_household_idx", "household_id", "stock_lot_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    stock_lot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_lots.id"), nullable=False)
    # Who caused the stock movement. Old ledger rows remain nullable after the
    # migration because there is no safe way to reconstruct their actor.
    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    dose_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dose_events.id"))
    reverses_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_transactions.id")
    )
    transaction_type: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_delta: Mapped[Decimal] = mapped_column(ExactDecimal, nullable=False)
    canonical_unit: Mapped[str] = mapped_column(Text, nullable=False)
    # Snapshots make a manual correction auditable without replaying every
    # historical transaction. They are nullable only for pre-migration rows.
    quantity_before: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    quantity_after: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    note: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class AiSettings(Base):
    """Manager-controlled OpenAI-compatible provider configuration.

    The API key follows DoseHearth's existing host-at-rest policy and is never
    serialized back through the API. A household-scoped primary key keeps this
    safe when the PostgreSQL multi-household profile is enabled later.
    """

    __tablename__ = "ai_settings"

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )
    base_url: Mapped[str | None] = mapped_column(Text)
    api_key: Mapped[str | None] = mapped_column(EncryptedText)
    ocr_model: Mapped[str | None] = mapped_column(Text)
    vision_model: Mapped[str | None] = mapped_column(Text)
    text_model: Mapped[str | None] = mapped_column(Text)
    request_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class Document(Base):
    """Immutable encrypted source material owned by one profile."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "document_type IN ('prescription', 'packaging_label', "
            "'discharge_instruction', 'lab_report', 'general_record', 'other')",
            name="documents_type_check",
        ),
        CheckConstraint(
            "status IN ('uploaded', 'processing', 'needs_review', 'reviewed', "
            "'rejected', 'failed')",
            name="documents_status_check",
        ),
        UniqueConstraint("household_id", "profile_id", "sha256", name="documents_profile_hash_key"),
        UniqueConstraint("storage_key", name="documents_storage_key_key"),
        Index("documents_household_profile_idx", "household_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    document_type: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="uploaded")
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    locale: Mapped[str | None] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class OcrRun(Base):
    """One reproducible extraction attempt; output never mutates a regimen."""

    __tablename__ = "ocr_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name="ocr_runs_status_check",
        ),
        Index("ocr_runs_household_document_idx", "household_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    engine: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(120), nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(512))
    locale: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    raw_text: Mapped[str | None] = mapped_column(EncryptedText)
    provenance: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class ExtractedField(Base):
    """Field proposal with geometry, provenance, confidence, and review state."""

    __tablename__ = "extracted_fields"
    __table_args__ = (
        CheckConstraint(
            "review_status IN ('pending', 'confirmed', 'corrected', 'rejected')",
            name="extracted_fields_review_status_check",
        ),
        Index("extracted_fields_household_document_idx", "household_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    ocr_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ocr_runs.id", ondelete="CASCADE"), nullable=False
    )
    field_key: Mapped[str] = mapped_column(String(120), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    candidate: Mapped[Any] = mapped_column(SaJSON, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    bounding_box: Mapped[dict[str, Any] | None] = mapped_column(SaJSON)
    confidence: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    model_id: Mapped[str | None] = mapped_column(String(512))
    model_version: Mapped[str | None] = mapped_column(String(120))
    warnings: Mapped[list[str]] = mapped_column(SaJSON, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    reviewed_value: Mapped[Any | None] = mapped_column(SaJSON)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class PrescriptionVersion(Base):
    """Immutable manager-approved projection of a prescription source."""

    __tablename__ = "prescription_versions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'approved', 'activated', 'rejected')",
            name="prescription_versions_status_check",
        ),
        UniqueConstraint(
            "household_id",
            "profile_id",
            "version_number",
            name="prescription_versions_profile_version_key",
        ),
        Index("prescription_versions_household_profile_idx", "household_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reviewed_fields: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    activated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class BackupSettings(Base):
    """Encrypted scheduled-backup configuration for one household."""

    __tablename__ = "backup_settings"

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    interval_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    retention_count: Mapped[int] = mapped_column(Integer, nullable=False, default=14)
    local_directory: Mapped[str | None] = mapped_column(Text)
    encryption_passphrase: Mapped[str | None] = mapped_column(EncryptedText)
    webdav_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    webdav_url: Mapped[str | None] = mapped_column(Text)
    webdav_username: Mapped[str | None] = mapped_column(Text)
    webdav_password: Mapped[str | None] = mapped_column(EncryptedText)
    s3_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    s3_endpoint: Mapped[str | None] = mapped_column(Text)
    s3_bucket: Mapped[str | None] = mapped_column(String(255))
    s3_prefix: Mapped[str] = mapped_column(String(512), nullable=False, default="dosehearth")
    s3_region: Mapped[str] = mapped_column(String(64), nullable=False, default="us-east-1")
    s3_access_key: Mapped[str | None] = mapped_column(EncryptedText)
    s3_secret_key: Mapped[str | None] = mapped_column(EncryptedText)
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class BackupRun(Base):
    """Durable creation, upload, and disposable-restore evidence."""

    __tablename__ = "backup_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="backup_runs_status_check",
        ),
        CheckConstraint(
            "kind IN ('manual', 'scheduled', 'pre_upgrade', 'restore_verification')",
            name="backup_runs_kind_check",
        ),
        Index("backup_runs_household_started_idx", "household_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    backup_name: Mapped[str | None] = mapped_column(String(255))
    local_path: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    schema_revision: Mapped[str | None] = mapped_column(String(64))
    destinations: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False, default=dict)
    restore_verified_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class OperationalAlert(Base):
    """Non-clinical Attention item, such as failed backup verification."""

    __tablename__ = "operational_alerts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name="operational_alerts_status_check",
        ),
        Index("operational_alerts_household_status_idx", "household_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[uuid.UUID | None] = mapped_column()
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=_now, onupdate=_now
    )


class ShareGrant(Base):
    """Expiring read-only projection; the clear token is never stored."""

    __tablename__ = "share_grants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'revoked', 'expired')",
            name="share_grants_status_check",
        ),
        UniqueConstraint("token_hash", name="share_grants_token_hash_key"),
        Index("share_grants_household_profile_idx", "household_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    categories: Mapped[list[str]] = mapped_column(SaJSON, nullable=False)
    projection: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    last_accessed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class ShareTokenDirectory(Base):
    """Opaque-token routing record outside tenant RLS; contains no projection."""

    __tablename__ = "share_token_directory"
    __table_args__ = (UniqueConstraint("share_grant_id", name="share_token_directory_grant_key"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    share_grant_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class InteropImport(Base):
    """FHIR/import payload retained as an encrypted review draft."""

    __tablename__ = "interop_imports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('needs_review', 'reviewed', 'activated', 'rejected')",
            name="interop_imports_status_check",
        ),
        Index("interop_imports_household_profile_idx", "household_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    adapter: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="needs_review")
    source_payload: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    proposed_fields: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False, default=dict)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("audit_events_household_time_idx", "household_id", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[uuid.UUID | None] = mapped_column()
    security_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    details: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
