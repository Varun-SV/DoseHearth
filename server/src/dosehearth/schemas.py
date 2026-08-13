"""Request and response models for the DoseHearth HTTP API."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from dosehearth.domain.scheduling import (
    AmbiguousTimePolicy,
    FixedLocalRule,
    IntervalRule,
    PrnPolicy,
    TimezoneBehavior,
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------
# Schedule rules
#
# A regimen stores one of these as JSON. They are the serialized form of the
# dataclasses in dosehearth.domain.scheduling, which stay free of transport
# concerns.
# --------------------------------------------------------------------------


class FixedScheduleRule(BaseModel):
    kind: Literal["fixed"] = "fixed"
    local_times: list[str] = Field(min_length=1, max_length=24)
    weekdays: list[int] = Field(default_factory=lambda: list(range(7)))
    ambiguous_time_policy: Literal["earlier", "later"] = "earlier"

    @field_validator("local_times")
    @classmethod
    def _parse_times(cls, value: list[str]) -> list[str]:
        for item in value:
            try:
                time.fromisoformat(item)
            except ValueError as error:
                raise ValueError(f"invalid local time {item!r}; expected HH:MM") from error
        return value

    @field_validator("weekdays")
    @classmethod
    def _check_weekdays(cls, value: list[int]) -> list[int]:
        if not value or any(day < 0 or day > 6 for day in value):
            raise ValueError("weekdays must be between 0 (Monday) and 6 (Sunday)")
        return value

    def to_domain(self, rule_id: UUID, home_timezone: str, behavior: str) -> FixedLocalRule:
        return FixedLocalRule(
            rule_id=rule_id,
            local_times=tuple(time.fromisoformat(item) for item in self.local_times),
            home_timezone=home_timezone,
            timezone_behavior=TimezoneBehavior(behavior),
            weekdays=frozenset(self.weekdays),
            ambiguous_time_policy=AmbiguousTimePolicy(self.ambiguous_time_policy),
        )


class IntervalScheduleRule(BaseModel):
    kind: Literal["interval"] = "interval"
    anchor_utc: datetime
    every_hours: Decimal = Field(gt=0, le=Decimal(24 * 30))

    def to_domain(self, rule_id: UUID) -> IntervalRule:
        return IntervalRule(
            rule_id=rule_id,
            anchor_utc=self.anchor_utc,
            every=timedelta(hours=float(self.every_hours)),
        )


class PrnScheduleRule(BaseModel):
    """As-needed dosing. Produces no scheduled occurrences; each request is
    checked against the prescriber-entered limits when it is logged."""

    kind: Literal["prn"] = "prn"
    max_doses: int = Field(gt=0, le=100)
    rolling_window_hours: Decimal = Field(gt=0, le=Decimal(24 * 30))
    minimum_interval_hours: Decimal | None = Field(default=None, ge=0)

    def to_domain(self) -> PrnPolicy:
        return PrnPolicy(
            max_doses=self.max_doses,
            rolling_window=timedelta(hours=float(self.rolling_window_hours)),
            minimum_interval=(
                timedelta(hours=float(self.minimum_interval_hours))
                if self.minimum_interval_hours is not None
                else None
            ),
        )


ScheduleRule = Annotated[
    FixedScheduleRule | IntervalScheduleRule | PrnScheduleRule,
    Field(discriminator="kind"),
]


# --------------------------------------------------------------------------
# Setup and authentication
# --------------------------------------------------------------------------


class SetupRequest(BaseModel):
    household_name: str = Field(min_length=1, max_length=200)
    default_timezone: str = Field(default="UTC", max_length=64)
    manager_login_name: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    manager_display_name: str = Field(min_length=1, max_length=200)
    manager_password: str = Field(min_length=12, max_length=256)


class LoginRequest(BaseModel):
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    # Shown when listing sessions so a person can tell their devices apart.
    client_label: str | None = Field(default=None, max_length=120)


class SessionResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    account_id: UUID
    household_id: UUID
    role: str
    display_name: str
    password_reset_required: bool = False


class PrincipalResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    household_id: UUID
    role: str
    password_reset_required: bool = False


# --------------------------------------------------------------------------
# Household resources
# --------------------------------------------------------------------------


class ProfileCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    profile_type: Literal["adult", "child", "dependent_adult", "pet"]
    timezone: str | None = Field(default=None, max_length=64)
    locale: str | None = Field(default=None, max_length=16)


class ProfileResponse(ORMModel):
    id: UUID
    display_name: str
    profile_type: str
    timezone: str | None
    locale: str | None
    archived_at: datetime | None


class UnitConversionInput(BaseModel):
    from_unit: str = Field(min_length=1, max_length=32)
    to_unit: str = Field(min_length=1, max_length=32)
    multiplier: Decimal = Field(gt=0)


class MedicationCreate(BaseModel):
    exact_wording: str = Field(min_length=1, max_length=500)
    canonical_unit: str = Field(min_length=1, max_length=32)
    active_ingredient: str | None = Field(default=None, max_length=200)
    strength_value: Decimal | None = Field(default=None, gt=0)
    strength_unit: str | None = Field(default=None, max_length=32)
    dose_form: str | None = Field(default=None, max_length=64)
    unit_conversions: list[UnitConversionInput] = Field(default_factory=list)


class MedicationResponse(ORMModel):
    id: UUID
    exact_wording: str
    active_ingredient: str | None
    strength_value: Decimal | None
    strength_unit: str | None
    dose_form: str | None
    canonical_unit: str
    unit_conversions: list[UnitConversionInput]


class RegimenCreate(BaseModel):
    profile_id: UUID
    medication_id: UUID
    schedule_rule: ScheduleRule
    dose_quantity: Decimal = Field(gt=0)
    dose_unit: str = Field(min_length=1, max_length=32)
    home_timezone: str = Field(min_length=1, max_length=64)
    timezone_behavior: Literal["home", "travel_local", "elapsed"] = "home"
    instructions_as_written: str | None = Field(default=None, max_length=1000)
    start_at: datetime
    end_at: datetime | None = None
    # Safety rule: a new prescription never silently stops or replaces an
    # active one. When another active regimen already covers this profile and
    # medication, the caller must say which it replaces, or state that both are
    # meant to run at once.
    supersedes_regimen_id: UUID | None = None
    acknowledge_concurrent: bool = False


class RegimenStop(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class RegimenResponse(BaseModel):
    id: UUID
    profile_id: UUID
    medication_id: UUID
    medication_wording: str
    status: str
    schedule_rule: dict
    dose_quantity: Decimal
    dose_unit: str
    home_timezone: str
    timezone_behavior: str
    instructions_as_written: str | None
    start_at: datetime
    end_at: datetime | None
    stopped_at: datetime | None


class StockLotCreate(BaseModel):
    medication_id: UUID
    quantity: Decimal = Field(gt=0)
    canonical_unit: str = Field(min_length=1, max_length=32)
    batch_number: str | None = Field(default=None, max_length=64)
    expires_on: datetime | None = None
    acquired_on: datetime | None = None
    location: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)


class StockLotResponse(BaseModel):
    id: UUID
    medication_id: UUID
    quantity: Decimal
    canonical_unit: str
    batch_number: str | None
    expires_on: datetime | None
    acquired_on: datetime | None
    location: str | None


class StockAdjustment(BaseModel):
    """An explicit inventory correction. Stock never moves as a side effect of
    a reminder; only a confirmed dose or one of these changes it."""

    quantity_delta: Decimal = Field(description="Signed change in the lot canonical unit")
    transaction_type: Literal["purchase", "adjust", "discard", "expire", "correction"]
    note: str | None = Field(default=None, max_length=500)

    @field_validator("quantity_delta")
    @classmethod
    def _non_zero(cls, value: Decimal) -> Decimal:
        if value == 0:
            raise ValueError("quantity_delta cannot be zero")
        return value


class InventoryTransactionResponse(BaseModel):
    id: UUID
    stock_lot_id: UUID
    medication_id: UUID
    dose_event_id: UUID | None
    actor_account_id: UUID | None
    actor_display_name: str | None
    transaction_type: str
    quantity_delta: Decimal
    canonical_unit: str
    quantity_before: Decimal | None
    quantity_after: Decimal | None
    note: str | None
    occurred_at: datetime


class InventoryForecastResponse(BaseModel):
    medication_id: UUID
    usable_quantity: Decimal
    unit: str
    projected_daily_use: Decimal
    days_remaining: Decimal | None
    projected_runout_at: datetime | None
    expired_lot_ids: list[UUID]
    expiring_lot_ids: list[UUID]
    disclaimer: str


# --------------------------------------------------------------------------
# Schedule and dose logging
# --------------------------------------------------------------------------


class ScheduledDoseResponse(BaseModel):
    occurrence_id: UUID
    regimen_id: UUID
    profile_id: UUID
    profile_name: str
    medication_id: UUID
    medication_wording: str
    scheduled_at: datetime
    nominal_local: datetime | None
    timezone: str | None
    dose_quantity: Decimal
    dose_unit: str
    status: Literal["upcoming", "due", "overdue", "taken", "skipped", "refused", "missed"]
    recorded_action: str | None
    recorded_at: datetime | None


class SchedulePreviewRequest(BaseModel):
    """Preview a rule before saving it as a regimen, so a manager can see what
    a schedule actually produces across DST boundaries."""

    schedule_rule: ScheduleRule
    home_timezone: str = Field(min_length=1, max_length=64)
    timezone_behavior: Literal["home", "travel_local", "elapsed"] = "home"
    travel_timezone: str | None = Field(default=None, max_length=64)
    window_start: datetime
    window_end: datetime


class OccurrenceResponse(BaseModel):
    occurrence_id: UUID
    scheduled_at: datetime
    nominal_local: datetime | None
    timezone: str | None


class DoseEventCreate(BaseModel):
    regimen_id: UUID
    occurrence_id: UUID
    action: Literal["taken", "skipped", "refused", "missed"]
    occurred_at: datetime
    device_id: UUID
    device_sequence: int = Field(ge=0)
    note: str | None = Field(default=None, max_length=500)


class DoseEventResponse(BaseModel):
    id: UUID
    regimen_id: UUID
    profile_id: UUID
    occurrence_id: UUID
    action: str
    occurred_at: datetime
    recorded_at: datetime
    note: str | None
    inventory_applied: bool
    duplicate: bool = False


class PrnCheckResponse(BaseModel):
    permitted: bool
    next_permitted_at: datetime | None
    reason: str | None


# --------------------------------------------------------------------------
# Household membership and credentials
# --------------------------------------------------------------------------

MINIMUM_PASSWORD_LENGTH = 12


class MemberCreate(BaseModel):
    """Invite a person into the household.

    The manager sets a starting password and hands it over out of band. It is
    marked as needing replacement, so it grants a sign-in and nothing else
    until the holder chooses their own.
    """

    login_name: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=200)
    role: Literal["manager", "member", "caregiver", "guest"]
    initial_password: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=256)
    # Caregiver access is meant to be time-limited; the model allows it for any
    # role so a temporary manager is expressible too. Aware-only: a naive value
    # would blow up comparing against datetime.now(UTC) below with a 500
    # instead of a validation error, and UtcDateTime rejects it at persist time.
    expires_at: AwareDatetime | None = None


class MemberResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    role: str
    expires_at: datetime | None
    disabled_at: datetime | None
    password_reset_required: bool
    created_at: datetime


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=256)


class PasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=256)


class SessionSummary(BaseModel):
    id: UUID
    client_label: str | None
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    current: bool


class AuditEventResponse(BaseModel):
    id: UUID
    actor_account_id: UUID | None
    event_type: str
    target_type: str | None
    target_id: UUID | None
    security_mandatory: bool
    details: dict
    occurred_at: datetime
