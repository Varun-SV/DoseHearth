"""ORM models for the DoseHearth household server.

These mirror ``db/schema.sql``, which remains the PostgreSQL reference for the
row-level-security policies that enforce household isolation at the database
layer. The tables backing document capture and AI extraction
(``documents``, ``extracted_fields``, ``share_grants``) are intentionally not
mapped here: that feature is not implemented, and mapping unused tables would
reintroduce the scaffolding this MVP removes.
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


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    return datetime.now(UTC)


class Household(Base):
    __tablename__ = "households"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    default_locale: Mapped[str] = mapped_column(Text, nullable=False, default="en")
    default_timezone: Mapped[str] = mapped_column(Text, nullable=False, default="UTC")
    push_relay_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)
    reminders_advanced_through: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )

    profiles: Mapped[list[Profile]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    login_name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Set when a manager creates or resets an account. The holder can sign in
    # but may do nothing else until they choose their own password, so a
    # manager-chosen secret is never a lasting credential.
    password_reset_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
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
    # Stored lowercased so casing cannot be used to sidestep the limit. This is
    # the name as submitted, which may not correspond to a real account.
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
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    instructions_as_written: Mapped[str | None] = mapped_column(Text)
    schedule_rule: Mapped[dict[str, Any]] = mapped_column(SaJSON, nullable=False)
    # Reminder delivery is administrative policy entered by the household,
    # not a clinical recommendation. Keeping it with the immutable regimen
    # version makes a historical escalation explainable.
    reminder_policy: Mapped[dict[str, Any]] = mapped_column(
        SaJSON, nullable=False, default=dict
    )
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
    __table_args__ = (
        Index("routine_anchors_household_profile_idx", "household_id", "profile_id"),
    )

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
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dose_events.id")
    )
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
        UniqueConstraint(
            "household_id", "occurrence_id", name="reminder_states_occurrence_key"
        ),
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
        UniqueConstraint(
            "household_id", "occurrence_id", name="caregiver_alerts_occurrence_key"
        ),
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
        CheckConstraint(
            "platform IN ('android', 'ios')", name="push_subscriptions_platform_check"
        ),
        Index("push_subscriptions_household_idx", "household_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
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
    relay_token: Mapped[str | None] = mapped_column(Text)
    smtp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    smtp_host: Mapped[str | None] = mapped_column(String(255))
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    smtp_security: Mapped[str] = mapped_column(String(16), nullable=False, default="starttls")
    smtp_username: Mapped[str | None] = mapped_column(Text)
    smtp_password: Mapped[str | None] = mapped_column(Text)
    smtp_from_address: Mapped[str | None] = mapped_column(String(320))
    smtp_recipients: Mapped[list[str]] = mapped_column(SaJSON, nullable=False, default=list)
    webhook_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    webhook_url: Mapped[str | None] = mapped_column(Text)
    webhook_secret: Mapped[str | None] = mapped_column(Text)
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
        Index(
            "notification_deliveries_pending_idx", "status", "next_attempt_at"
        ),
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
    api_key: Mapped[str | None] = mapped_column(Text)
    ocr_model: Mapped[str | None] = mapped_column(Text)
    vision_model: Mapped[str | None] = mapped_column(Text)
    text_model: Mapped[str | None] = mapped_column(Text)
    request_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=_now)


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
