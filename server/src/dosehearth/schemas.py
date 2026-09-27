"""Request and response models for the DoseHearth HTTP API."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from dosehearth.domain.scheduling import (
    AmbiguousTimePolicy,
    CalendarLocalRule,
    CalendarRecurrence,
    CalendarRecurrenceKind,
    FixedLocalRule,
    IntervalRule,
    PrnPolicy,
    RelativeLocalRule,
    TimezoneBehavior,
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# A dose's recorded outcome. Inventory effects follow the entered schedule policy.
DoseResolutionAction = Literal[
    "taken", "skipped", "refused", "held", "vomited", "missed", "other"
]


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
    anchor_utc: AwareDatetime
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


class ReminderPolicy(BaseModel):
    """Household-entered reminder policy for one regimen version.

    These timings control administrative alerts only; DoseHearth never derives
    them from medication data or treats them as clinical instructions.
    """

    enabled: bool = True
    due_grace_minutes: int = Field(default=60, ge=1, le=1440)
    re_alert_interval_minutes: int = Field(default=15, ge=1, le=1440)
    max_re_alerts: int = Field(default=2, ge=0, le=20)
    escalation_after_minutes: int = Field(default=90, ge=1, le=10080)
    channels: list[Literal["in_app", "push", "smtp", "webhook"]] = Field(
        default_factory=lambda: ["in_app"]
    )

    @field_validator("channels")
    @classmethod
    def _unique_channels(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("reminder policy channels must be unique")
        if "in_app" not in value:
            raise ValueError(
                "the in-app Attention inbox is the required authoritative escalation channel"
            )
        return value

    @model_validator(mode="after")
    def _escalation_after_grace(self) -> ReminderPolicy:
        if self.escalation_after_minutes < self.due_grace_minutes:
            raise ValueError("escalation must not begin before the due grace period ends")
        return self


# Schedule model V2 ---------------------------------------------------------


class DoseVariantInput(BaseModel):
    """What is prescribed and what that means for recorded stock.

    Keeping the two quantities separate lets DoseHearth represent, for
    example, a prescribed 10 mg dose that consumes two 5 mg tablets without
    pretending milligrams and tablets are interchangeable inventory units.
    """

    variant_id: UUID = Field(default_factory=uuid4)
    label: str = Field(min_length=1, max_length=120)
    prescribed_quantity: Decimal = Field(gt=0)
    prescribed_unit: str = Field(min_length=1, max_length=32)
    inventory_quantity: Decimal = Field(gt=0)
    inventory_unit: str = Field(min_length=1, max_length=32)


class CalendarRecurrenceInput(BaseModel):
    kind: Literal["daily", "weekly", "specific_dates", "cycle"]
    anchor_date: date | None = None
    interval: int = Field(default=1, ge=1, le=3650)
    weekdays: list[int] = Field(default_factory=list)
    specific_dates: list[date] = Field(default_factory=list, max_length=3660)
    on_days: int | None = Field(default=None, ge=1, le=3650)
    off_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("weekdays")
    @classmethod
    def _valid_weekdays(cls, value: list[int]) -> list[int]:
        if any(day < 0 or day > 6 for day in value):
            raise ValueError("weekdays must be between 0 (Monday) and 6 (Sunday)")
        if len(value) != len(set(value)):
            raise ValueError("weekdays cannot contain duplicates")
        return value

    @model_validator(mode="after")
    def _valid_shape(self) -> CalendarRecurrenceInput:
        if self.kind in {"daily", "weekly", "cycle"} and self.anchor_date is None:
            raise ValueError(f"{self.kind} recurrence requires anchor_date")
        if self.kind == "weekly" and not self.weekdays:
            raise ValueError("weekly recurrence requires at least one weekday")
        if self.kind == "specific_dates" and not self.specific_dates:
            raise ValueError("specific-date recurrence requires at least one date")
        if self.kind == "cycle" and (self.on_days is None or self.off_days is None):
            raise ValueError("cycle recurrence requires on_days and off_days")
        return self

    def to_domain(self) -> CalendarRecurrence:
        return CalendarRecurrence(
            kind=CalendarRecurrenceKind(self.kind),
            anchor_date=self.anchor_date,
            interval=self.interval,
            weekdays=frozenset(self.weekdays),
            specific_dates=frozenset(self.specific_dates),
            on_days=self.on_days,
            off_days=self.off_days,
        )


class CalendarScheduleRuleV2(BaseModel):
    kind: Literal["calendar"] = "calendar"
    rule_id: UUID = Field(default_factory=uuid4)
    dose_variant_id: UUID
    local_times: list[str] = Field(min_length=1, max_length=24)
    recurrence: CalendarRecurrenceInput
    included_dates: list[date] = Field(default_factory=list, max_length=3660)
    excluded_dates: list[date] = Field(default_factory=list, max_length=3660)
    active_from: date | None = None
    active_until: date | None = None
    ambiguous_time_policy: Literal["earlier", "later"] = "earlier"

    @field_validator("local_times")
    @classmethod
    def _parse_times(cls, value: list[str]) -> list[str]:
        parsed: list[str] = []
        for item in value:
            try:
                parsed_time = time.fromisoformat(item)
            except ValueError as error:
                raise ValueError(f"invalid local time {item!r}; expected HH:MM") from error
            if parsed_time.tzinfo is not None:
                raise ValueError("local times must not include a timezone")
            parsed.append(parsed_time.isoformat(timespec="minutes"))
        if len(parsed) != len(set(parsed)):
            raise ValueError("local_times cannot contain duplicates")
        return parsed

    @model_validator(mode="after")
    def _valid_dates(self) -> CalendarScheduleRuleV2:
        if self.active_from and self.active_until and self.active_until < self.active_from:
            raise ValueError("active_until cannot be before active_from")
        if set(self.included_dates) & set(self.excluded_dates):
            raise ValueError("a date cannot be both included and excluded")
        return self

    def to_domain(self, home_timezone: str, behavior: str) -> CalendarLocalRule:
        return CalendarLocalRule(
            rule_id=self.rule_id,
            local_times=tuple(time.fromisoformat(item) for item in self.local_times),
            recurrence=self.recurrence.to_domain(),
            home_timezone=home_timezone,
            timezone_behavior=TimezoneBehavior(behavior),
            included_dates=frozenset(self.included_dates),
            excluded_dates=frozenset(self.excluded_dates),
            active_from=self.active_from,
            active_until=self.active_until,
            ambiguous_time_policy=AmbiguousTimePolicy(self.ambiguous_time_policy),
            dose_variant=str(self.dose_variant_id),
        )


class RelativeScheduleRuleV2(BaseModel):
    kind: Literal["relative"] = "relative"
    rule_id: UUID = Field(default_factory=uuid4)
    dose_variant_id: UUID
    routine_anchor_id: UUID
    offset_minutes: int = Field(ge=-1440, le=1440)
    recurrence: CalendarRecurrenceInput
    included_dates: list[date] = Field(default_factory=list, max_length=3660)
    excluded_dates: list[date] = Field(default_factory=list, max_length=3660)
    active_from: date | None = None
    active_until: date | None = None
    ambiguous_time_policy: Literal["earlier", "later"] = "earlier"

    @model_validator(mode="after")
    def _valid_dates(self) -> RelativeScheduleRuleV2:
        if self.active_from and self.active_until and self.active_until < self.active_from:
            raise ValueError("active_until cannot be before active_from")
        if set(self.included_dates) & set(self.excluded_dates):
            raise ValueError("a date cannot be both included and excluded")
        return self

    def to_domain(self, home_timezone: str, behavior: str) -> RelativeLocalRule:
        return RelativeLocalRule(
            rule_id=self.rule_id,
            anchor_id=self.routine_anchor_id,
            offset=timedelta(minutes=self.offset_minutes),
            recurrence=self.recurrence.to_domain(),
            home_timezone=home_timezone,
            timezone_behavior=TimezoneBehavior(behavior),
            included_dates=frozenset(self.included_dates),
            excluded_dates=frozenset(self.excluded_dates),
            active_from=self.active_from,
            active_until=self.active_until,
            ambiguous_time_policy=AmbiguousTimePolicy(self.ambiguous_time_policy),
            dose_variant=str(self.dose_variant_id),
        )


class ElapsedScheduleRuleV2(BaseModel):
    kind: Literal["elapsed_interval"] = "elapsed_interval"
    rule_id: UUID = Field(default_factory=uuid4)
    dose_variant_id: UUID
    anchor_utc: AwareDatetime
    every_minutes: Decimal = Field(ge=1, le=Decimal(60 * 24 * 30))

    def to_domain(self) -> IntervalRule:
        return IntervalRule(
            rule_id=self.rule_id,
            anchor_utc=self.anchor_utc,
            every=timedelta(minutes=float(self.every_minutes)),
            dose_variant=str(self.dose_variant_id),
        )


class PrnScheduleRuleV2(BaseModel):
    kind: Literal["prn"] = "prn"
    rule_id: UUID = Field(default_factory=uuid4)
    dose_variant_id: UUID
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


ScheduleRuleV2 = Annotated[
    CalendarScheduleRuleV2
    | RelativeScheduleRuleV2
    | ElapsedScheduleRuleV2
    | PrnScheduleRuleV2,
    Field(discriminator="kind"),
]


class SchedulePlanV2(BaseModel):
    version: Literal[2] = 2
    inventory_consuming_actions: list[DoseResolutionAction] = Field(
        default_factory=lambda: ["taken"], min_length=1, max_length=7
    )

    @field_validator("inventory_consuming_actions")
    @classmethod
    def _consuming_actions(cls, value: list[DoseResolutionAction]) -> list[DoseResolutionAction]:
        if "taken" not in value:
            raise ValueError("inventory_consuming_actions must include 'taken'")
        return list(dict.fromkeys(value))

    dose_variants: list[DoseVariantInput] = Field(min_length=1, max_length=64)
    rules: list[ScheduleRuleV2] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _valid_references(self) -> SchedulePlanV2:
        variant_ids = [item.variant_id for item in self.dose_variants]
        if len(variant_ids) != len(set(variant_ids)):
            raise ValueError("dose variant IDs must be unique")
        rule_ids = [item.rule_id for item in self.rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("schedule rule IDs must be unique")
        unknown = {item.dose_variant_id for item in self.rules} - set(variant_ids)
        if unknown:
            raise ValueError("every schedule rule must reference a defined dose variant")
        return self

    def variant(self, variant_id: UUID | str) -> DoseVariantInput:
        expected = UUID(str(variant_id))
        return next(item for item in self.dose_variants if item.variant_id == expected)


# --------------------------------------------------------------------------
# Setup and authentication
# --------------------------------------------------------------------------


class SetupRequest(BaseModel):
    household_name: str = Field(min_length=1, max_length=200)
    household_slug: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$"
    )
    default_timezone: str = Field(default="UTC", max_length=64)
    manager_login_name: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    manager_display_name: str = Field(min_length=1, max_length=200)
    manager_password: str = Field(min_length=12, max_length=256)
    client_kind: Literal["bearer", "web"] = "bearer"

    @field_validator("default_timezone")
    @classmethod
    def _setup_timezone_exists(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("default_timezone must be an IANA timezone") from exc
        return value


class LoginRequest(BaseModel):
    household_slug: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$"
    )
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    # Shown when listing sessions so a person can tell their devices apart.
    client_label: str | None = Field(default=None, max_length=120)
    client_kind: Literal["bearer", "web"] = "bearer"


class SessionResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    account_id: UUID
    household_id: UUID
    household_slug: str
    role: str
    display_name: str
    password_reset_required: bool = False
    browser_session: bool = False


class PrincipalResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    household_id: UUID
    household_slug: str
    role: str
    password_reset_required: bool = False


# --------------------------------------------------------------------------
# Household resources
# --------------------------------------------------------------------------


class HouseholdTimezoneUpdate(BaseModel):
    """A manager's explicit repair of the household timezone.

    The value is only ever changed through a deliberate request like this
    one: an installation carrying a timezone this build cannot resolve keeps
    it until a person decides what it should have been, because guessing
    would silently restate recorded dose times.
    """

    default_timezone: str = Field(min_length=1, max_length=64)


class HouseholdTimezoneResponse(BaseModel):
    default_timezone: str
    resolvable: bool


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


class RoutineAnchorCreate(BaseModel):
    profile_id: UUID
    label: str = Field(min_length=1, max_length=120)
    default_local_time: time

    @field_validator("label")
    @classmethod
    def _non_blank_label(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("routine anchor label cannot be blank")
        return stripped

    @field_validator("default_local_time")
    @classmethod
    def _naive_local_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("routine anchor time must not include a timezone")
        return value


class RoutineAnchorResponse(ORMModel):
    id: UUID
    profile_id: UUID
    label: str
    default_local_time: time
    archived_at: datetime | None


class RoutineAnchorOverrideUpsert(BaseModel):
    local_date: date
    local_time: time | None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("local_time")
    @classmethod
    def _naive_override_time(cls, value: time | None) -> time | None:
        if value is not None and value.tzinfo is not None:
            raise ValueError("routine override time must not include a timezone")
        return value


class RoutineAnchorOverrideResponse(ORMModel):
    id: UUID
    routine_anchor_id: UUID
    local_date: date
    local_time: time | None
    note: str | None


class RoutineEventCreate(BaseModel):
    profile_id: UUID
    routine_anchor_id: UUID
    occurred_at: AwareDatetime
    device_id: UUID
    device_sequence: int = Field(ge=0)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("occurred_at")
    @classmethod
    def _not_in_the_future(cls, value: datetime) -> datetime:
        # A future observation is not late data entry, it is impossible: the
        # routine has not happened yet. Live relative-schedule projection
        # would otherwise treat it as the actual anchor time and move the
        # corresponding medication occurrence and reminder to it. A small
        # tolerance absorbs ordinary client/server clock drift without
        # opening the door to a genuinely future-dated event.
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("occurred_at cannot be materially in the future")
        return value


class RoutineEventResponse(ORMModel):
    id: UUID
    profile_id: UUID
    routine_anchor_id: UUID
    occurred_at: datetime
    device_id: UUID
    device_sequence: int
    note: str | None
    duplicate: bool = False


class TravelContextCreate(BaseModel):
    profile_id: UUID
    timezone: str = Field(min_length=1, max_length=64)
    effective_from: AwareDatetime
    effective_until: AwareDatetime | None = None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("timezone")
    @classmethod
    def _valid_travel_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError) as error:
            raise ValueError(f"unknown IANA timezone {value!r}") from error
        return value

    @model_validator(mode="after")
    def _valid_effective_range(self) -> TravelContextCreate:
        if self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("effective_until must be after effective_from")
        return self


class TravelContextResponse(ORMModel):
    id: UUID
    profile_id: UUID
    timezone: str
    effective_from: datetime
    effective_until: datetime | None
    verified_by: UUID
    note: str | None
    created_at: datetime


class TravelContextEnd(BaseModel):
    effective_until: AwareDatetime


class TravelImpactResponse(BaseModel):
    occurrence_id: UUID
    regimen_id: UUID
    medication_wording: str
    before_scheduled_at: datetime | None
    before_timezone: str | None
    after_scheduled_at: datetime | None
    after_timezone: str | None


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
    schedule: SchedulePlanV2 | None = None
    # V1 input remains accepted so existing 0.1.6 clients can upgrade without
    # a flag day. It is normalized once, and the generated IDs are persisted.
    schedule_rule: ScheduleRule | None = None
    dose_quantity: Decimal | None = Field(default=None, gt=0)
    dose_unit: str | None = Field(default=None, min_length=1, max_length=32)
    home_timezone: str = Field(min_length=1, max_length=64)
    timezone_behavior: Literal["home", "travel_local", "elapsed"] = "home"
    instructions_as_written: str | None = Field(default=None, max_length=1000)
    reminder_policy: ReminderPolicy = Field(default_factory=ReminderPolicy)
    start_at: AwareDatetime
    end_at: AwareDatetime | None = None
    # Safety rule: a new prescription never silently stops or replaces an
    # active one. When another active regimen already covers this profile and
    # medication, the caller must say which it replaces, or state that both are
    # meant to run at once.
    supersedes_regimen_id: UUID | None = None
    acknowledge_concurrent: bool = False
    # None (the default) permits every DoseResolutionAction, matching prior
    # behavior. A prescriber can narrow this per regimen -- e.g. a controlled
    # substance that should never be logged as "held" for later use.
    allowed_actions: list[DoseResolutionAction] | None = None

    @field_validator("home_timezone")
    @classmethod
    def _valid_home_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError) as error:
            raise ValueError(f"unknown IANA timezone {value!r}") from error
        return value

    @field_validator("allowed_actions")
    @classmethod
    def _valid_allowed_actions(
        cls, value: list[DoseResolutionAction] | None
    ) -> list[DoseResolutionAction] | None:
        if value is None:
            return None
        if "taken" not in value:
            # A policy that can never confirm the dose was taken makes the
            # regimen impossible to resolve normally.
            raise ValueError("allowed_actions must include 'taken'")
        # De-duplicate while preserving the caller's ordering.
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _normalize_schedule(self) -> RegimenCreate:
        if self.schedule is not None and self.schedule_rule is not None:
            raise ValueError("supply schedule or legacy schedule_rule, not both")
        if self.schedule is None:
            if self.schedule_rule is None or self.dose_quantity is None or self.dose_unit is None:
                raise ValueError(
                    "schedule is required; legacy clients must supply schedule_rule, "
                    "dose_quantity, and dose_unit"
                )
            variant = DoseVariantInput(
                label="Default dose",
                prescribed_quantity=self.dose_quantity,
                prescribed_unit=self.dose_unit,
                inventory_quantity=self.dose_quantity,
                inventory_unit=self.dose_unit,
            )
            legacy = self.schedule_rule
            if isinstance(legacy, FixedScheduleRule):
                start_date = self.start_at.astimezone(ZoneInfo(self.home_timezone)).date()
                if set(legacy.weekdays) == set(range(7)):
                    recurrence = CalendarRecurrenceInput(
                        kind="daily", anchor_date=start_date, interval=1
                    )
                else:
                    recurrence = CalendarRecurrenceInput(
                        kind="weekly",
                        anchor_date=start_date,
                        weekdays=legacy.weekdays,
                    )
                normalized_rule: ScheduleRuleV2 = CalendarScheduleRuleV2(
                    dose_variant_id=variant.variant_id,
                    local_times=legacy.local_times,
                    recurrence=recurrence,
                    ambiguous_time_policy=legacy.ambiguous_time_policy,
                )
            elif isinstance(legacy, IntervalScheduleRule):
                normalized_rule = ElapsedScheduleRuleV2(
                    dose_variant_id=variant.variant_id,
                    anchor_utc=legacy.anchor_utc,
                    every_minutes=legacy.every_hours * Decimal(60),
                )
            else:
                assert isinstance(legacy, PrnScheduleRule)
                normalized_rule = PrnScheduleRuleV2(
                    dose_variant_id=variant.variant_id,
                    max_doses=legacy.max_doses,
                    rolling_window_hours=legacy.rolling_window_hours,
                    minimum_interval_hours=legacy.minimum_interval_hours,
                )
            self.schedule = SchedulePlanV2(
                dose_variants=[variant],
                rules=[normalized_rule],
            )

        default_variant = self.schedule.dose_variants[0]
        self.dose_quantity = default_variant.inventory_quantity
        self.dose_unit = default_variant.inventory_unit
        # PRN rules generate no timed occurrences and have no timezone
        # behavior of their own, so they are exempt from the elapsed-only
        # check in both directions: a scheduled/PRN mix is otherwise
        # supported (the forecast service reports it as
        # scheduled_only_prn_excluded), and an elapsed regimen may still
        # carry an as-needed rule alongside its interval rule.
        if self.timezone_behavior == "elapsed" and any(
            item.kind not in {"elapsed_interval", "prn"} for item in self.schedule.rules
        ):
            raise ValueError("elapsed timezone behavior only supports elapsed interval rules")
        if self.timezone_behavior != "elapsed" and any(
            item.kind == "elapsed_interval" for item in self.schedule.rules
        ):
            raise ValueError("elapsed interval rules require elapsed timezone behavior")
        return self


class RegimenStop(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class RegimenResponse(BaseModel):
    id: UUID
    profile_id: UUID
    medication_id: UUID
    prescription_version_id: UUID | None = None
    medication_wording: str
    status: str
    schedule: SchedulePlanV2
    schedule_rule: dict
    dose_quantity: Decimal
    dose_unit: str
    home_timezone: str
    timezone_behavior: str
    instructions_as_written: str | None
    reminder_policy: ReminderPolicy
    start_at: datetime
    end_at: datetime | None
    stopped_at: datetime | None
    allowed_actions: list[DoseResolutionAction] | None
    # True only for an active travel_local regimen with no verified travel
    # context covering right now. Offline-first clients need this stated
    # rather than inferred from an empty occurrence list, which is equally
    # true of a PRN-only or not-yet-due rule that needs no travel context.
    travel_context_unresolved: bool = False


class StockLotCreate(BaseModel):
    medication_id: UUID
    quantity: Decimal = Field(gt=0)
    canonical_unit: str = Field(min_length=1, max_length=32)
    batch_number: str | None = Field(default=None, max_length=64)
    expires_on: date | None = None
    acquired_on: date | None = None
    location: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _valid_lot_dates(self) -> StockLotCreate:
        if self.expires_on and self.acquired_on and self.expires_on < self.acquired_on:
            raise ValueError("expires_on cannot be before acquired_on")
        return self


class StockLotResponse(BaseModel):
    id: UUID
    medication_id: UUID
    quantity: Decimal
    canonical_unit: str
    batch_number: str | None
    expires_on: date | None
    acquired_on: date | None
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
    reverses_transaction_id: UUID | None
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
    forecastability: str
    schedule_horizon_days: int
    disclaimer: str


# --------------------------------------------------------------------------
# Schedule and dose logging
# --------------------------------------------------------------------------


class ScheduledDoseResponse(BaseModel):
    allowed_actions: list[DoseResolutionAction] | None = None
    occurrence_id: UUID
    rule_id: UUID
    dose_variant_id: UUID
    dose_variant_label: str
    regimen_id: UUID
    profile_id: UUID
    profile_name: str
    medication_id: UUID
    medication_wording: str
    scheduled_at: datetime
    nominal_local: datetime | None
    nominal_slot: str | None
    timezone: str | None
    prescribed_quantity: Decimal
    prescribed_unit: str
    inventory_quantity: Decimal
    inventory_unit: str
    # Compatibility aliases for the 0.1.x web and mobile clients.
    dose_quantity: Decimal
    dose_unit: str
    status: Literal[
        "upcoming",
        "due",
        "overdue",
        "taken",
        "skipped",
        "refused",
        "held",
        "vomited",
        "missed",
        "other",
    ]
    recorded_action: str | None
    recorded_at: datetime | None
    resolution_revision: int
    inventory_status: str
    reminder_policy: ReminderPolicy
    reminder_status: str
    reminder_revision: int
    reminder_re_alert_count: int
    reminder_next_alert_at: datetime | None


class SchedulePreviewRequest(BaseModel):
    """Preview a rule before saving it as a regimen, so a manager can see what
    a schedule actually produces across DST boundaries."""

    schedule: SchedulePlanV2 | None = None
    schedule_rule: ScheduleRule | None = None
    profile_id: UUID | None = None
    home_timezone: str = Field(min_length=1, max_length=64)
    timezone_behavior: Literal["home", "travel_local", "elapsed"] = "home"
    travel_timezone: str | None = Field(default=None, max_length=64)
    window_start: AwareDatetime
    window_end: AwareDatetime

    @model_validator(mode="after")
    def _one_schedule_format(self) -> SchedulePreviewRequest:
        if (self.schedule is None) == (self.schedule_rule is None):
            raise ValueError("supply exactly one of schedule or legacy schedule_rule")
        return self


class OccurrenceResponse(BaseModel):
    occurrence_id: UUID
    rule_id: UUID
    dose_variant_id: UUID | None
    scheduled_at: datetime
    nominal_local: datetime | None
    nominal_slot: str | None
    timezone: str | None


class DoseEventCreate(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    regimen_id: UUID
    occurrence_id: UUID
    occurrence_kind: Literal["scheduled", "prn"] | None = None
    rule_id: UUID | None = None
    dose_variant_id: UUID | None = None
    scheduled_at: AwareDatetime | None = None
    expected_revision: int = Field(default=0, ge=0)
    action: DoseResolutionAction
    occurred_at: AwareDatetime
    device_id: UUID
    device_sequence: int = Field(ge=0)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("occurred_at")
    @classmethod
    def _not_materially_in_the_future(cls, value: datetime) -> datetime:
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("occurred_at cannot be materially in the future")
        return value


class DoseEventResponse(BaseModel):
    id: UUID
    regimen_id: UUID
    profile_id: UUID
    occurrence_id: UUID
    occurrence_kind: str
    rule_id: UUID
    dose_variant_id: UUID
    scheduled_at: datetime | None
    nominal_slot: str | None
    action: str
    revision: int
    supersedes_event_id: UUID | None
    occurred_at: datetime
    recorded_at: datetime
    note: str | None
    inventory_status: str
    inventory_applied: bool
    current: bool = True
    duplicate: bool = False


class ReminderInteractionCreate(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    regimen_id: UUID
    occurrence_id: UUID
    scheduled_at: AwareDatetime
    expected_revision: int = Field(default=0, ge=0)
    interaction: Literal["shown", "dismissed", "snoozed", "re_alerted"]
    snooze_until: AwareDatetime | None = None
    occurred_at: AwareDatetime
    device_id: UUID
    device_sequence: int = Field(ge=0)

    @model_validator(mode="after")
    def _snooze_contract(self) -> ReminderInteractionCreate:
        if self.interaction == "snoozed":
            if self.snooze_until is None:
                raise ValueError("snooze_until is required for a snoozed reminder")
            if self.snooze_until <= self.occurred_at:
                raise ValueError("snooze_until must be after occurred_at")
        elif self.snooze_until is not None:
            raise ValueError("snooze_until is only valid for a snoozed reminder")
        return self


class ReminderInteractionResponse(BaseModel):
    id: UUID
    regimen_id: UUID
    profile_id: UUID
    occurrence_id: UUID
    scheduled_at: datetime
    interaction: str
    snooze_until: datetime | None
    occurred_at: datetime
    recorded_at: datetime
    state_status: str
    revision: int
    re_alert_count: int
    next_alert_at: datetime | None
    duplicate: bool = False


class CaregiverAlertResponse(BaseModel):
    id: UUID
    occurrence_id: UUID
    regimen_id: UUID
    profile_id: UUID
    profile_name: str
    medication_wording: str
    scheduled_at: datetime
    status: str
    reason: str
    acknowledged_by: UUID | None
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ReminderAdvanceResponse(BaseModel):
    scanned_occurrences: int
    alerts_created: int
    alerts_resolved: int
    deliveries_queued: int


class PushSubscriptionRegister(BaseModel):
    device_id: UUID
    platform: Literal["android", "ios"]
    provider_token: str = Field(min_length=16, max_length=8192)


class PushRegistrationStatus(BaseModel):
    enabled: bool
    relay_mode: Literal["disabled", "self_hosted", "hosted_opaque"]
    registration_required: bool


class PushSubscriptionResponse(ORMModel):
    id: UUID
    device_id: UUID
    platform: str
    enabled: bool
    created_at: datetime
    updated_at: datetime


class NotificationSettingsUpdate(BaseModel):
    relay_mode: Literal["disabled", "self_hosted", "hosted_opaque"] | None = None
    relay_url: str | None = Field(default=None, max_length=2048)
    relay_token: str | None = Field(default=None, max_length=8192)
    clear_relay_token: bool = False
    smtp_enabled: bool | None = None
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: Literal["none", "starttls", "tls"] | None = None
    smtp_username: str | None = Field(default=None, max_length=512)
    smtp_password: str | None = Field(default=None, max_length=8192)
    clear_smtp_password: bool = False
    smtp_from_address: str | None = Field(default=None, max_length=320)
    smtp_recipients: list[str] | None = Field(default=None, max_length=100)
    webhook_enabled: bool | None = None
    # Escalation copies this verbatim into NotificationDelivery.recipient_key,
    # which is String(512) and part of the deliveries' unique target key. A
    # longer URL passed validation and saved fine, then raised a length error
    # inside advance_reminders on PostgreSQL -- rolling back that worker tick
    # and re-raising on every later one, so the alert was never queued at all.
    # 512 matches recipient_key and PushSubscription.opaque_handle beside it.
    webhook_url: str | None = Field(default=None, max_length=512)
    webhook_secret: str | None = Field(default=None, max_length=8192)
    clear_webhook_secret: bool = False

    @field_validator("smtp_from_address")
    @classmethod
    def _from_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if (
            not cleaned
            or "@" not in cleaned
            or any(char.isspace() for char in cleaned)
        ):
            raise ValueError("smtp_from_address must be a valid email address")
        return cleaned

    @field_validator("smtp_recipients")
    @classmethod
    def _email_recipients(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value]
        if any(
            not item or "@" not in item or any(char.isspace() for char in item)
            for item in cleaned
        ):
            raise ValueError("smtp_recipients must contain valid email addresses")
        if len(cleaned) != len(set(item.lower() for item in cleaned)):
            raise ValueError("smtp_recipients must be unique")
        return cleaned


class NotificationSettingsResponse(BaseModel):
    relay_mode: str
    relay_url: str | None
    relay_token_configured: bool
    smtp_enabled: bool
    smtp_host: str | None
    smtp_port: int
    smtp_security: str
    smtp_username: str | None
    smtp_password_configured: bool
    smtp_from_address: str | None
    smtp_recipients: list[str]
    webhook_enabled: bool
    webhook_url: str | None
    webhook_secret_configured: bool
    updated_at: datetime | None


class NotificationDeliveryResponse(ORMModel):
    id: UUID
    alert_id: UUID
    channel: str
    status: str
    attempts: int
    next_attempt_at: datetime
    delivered_at: datetime | None
    last_error: str | None


class DoseInventoryAttentionResponse(BaseModel):
    occurrence_id: UUID
    regimen_id: UUID
    profile_id: UUID
    current_event_id: UUID
    profile_name: str
    medication_wording: str
    prescribed_quantity: Decimal | None
    prescribed_unit: str | None
    inventory_quantity: Decimal | None
    inventory_unit: str | None
    action: str
    revision: int
    inventory_status: str
    updated_at: datetime


class InventoryReconciliationMark(BaseModel):
    note: str = Field(min_length=1, max_length=500)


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
