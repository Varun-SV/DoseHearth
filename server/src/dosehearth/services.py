"""Application services joining stored household data to the domain engine.

The modules under ``dosehearth.domain`` stay pure: they know nothing about
sessions, storage, or HTTP. This layer loads records, hands them to the domain
functions, and persists the results.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.domain.inventory import (
    ConversionGraph,
    InsufficientStockError,
    UnitConversion,
    consume_confirmed_dose,
    forecast_runout,
)
from dosehearth.domain.inventory import StockLot as DomainStockLot
from dosehearth.domain.scheduling import (
    Occurrence,
    PrnDecision,
    evaluate_prn_policy,
    generate_fixed_occurrences,
    generate_interval_occurrences,
)
from dosehearth.models import (
    AuditEvent,
    DoseEvent,
    InventoryTransaction,
    Medication,
    Profile,
    Regimen,
    StockLot,
)
from dosehearth.schemas import (
    FixedScheduleRule,
    IntervalScheduleRule,
    PrnScheduleRule,
)

# How long after its scheduled instant a dose is still presented as "due"
# rather than "overdue". Escalation policy is a separate concern.
DUE_GRACE = timedelta(minutes=int(os.getenv("DOSEHEARTH_DUE_GRACE_MINUTES", "60")))

NOT_MEDICAL_ADVICE = "Forecast from recorded inventory and regimen only; it is not medical advice."


class ServiceError(Exception):
    """A domain-level failure that maps to a 4xx response."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class ScheduledDose:
    occurrence: Occurrence
    regimen: Regimen
    profile: Profile
    medication: Medication
    status: str
    recorded_action: str | None
    recorded_at: datetime | None


@dataclass(frozen=True, slots=True)
class RecordedDose:
    event: DoseEvent
    inventory_applied: bool
    duplicate: bool


def parse_schedule_rule(raw: dict[str, Any]):
    kind = raw.get("kind")
    if kind == "fixed":
        return FixedScheduleRule.model_validate(raw)
    if kind == "interval":
        return IntervalScheduleRule.model_validate(raw)
    if kind == "prn":
        return PrnScheduleRule.model_validate(raw)
    raise ServiceError(f"unsupported schedule rule kind: {kind!r}")


def conversion_graph(medication: Medication) -> ConversionGraph:
    return ConversionGraph(
        [
            UnitConversion(
                from_unit=str(item["from_unit"]),
                to_unit=str(item["to_unit"]),
                multiplier=Decimal(str(item["multiplier"])),
            )
            for item in medication.unit_conversions or []
        ]
    )


def occurrences_for_regimen(
    regimen: Regimen,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
) -> list[Occurrence]:
    """Generate occurrences for one regimen, clamped to its validity period.

    PRN regimens deliberately produce nothing: an as-needed medicine has no
    scheduled instant, and inventing one would create false "missed" doses.
    """

    rule = parse_schedule_rule(regimen.schedule_rule)
    if isinstance(rule, PrnScheduleRule):
        return []

    effective_start = max(window_start, regimen.start_at)
    effective_end = window_end
    for boundary in (regimen.end_at, regimen.stopped_at):
        if boundary is not None:
            effective_end = min(effective_end, boundary)
    if effective_end <= effective_start:
        return []

    try:
        if isinstance(rule, FixedScheduleRule):
            return generate_fixed_occurrences(
                regimen.id,
                rule.to_domain(regimen.id, regimen.home_timezone, regimen.timezone_behavior),
                effective_start,
                effective_end,
                travel_timezone=travel_timezone,
            )
        return generate_interval_occurrences(
            regimen.id, rule.to_domain(regimen.id), effective_start, effective_end
        )
    except ValueError as error:
        raise ServiceError(str(error)) from error


def build_schedule(
    session: Session,
    household_id: UUID,
    window_start: datetime,
    window_end: datetime,
    *,
    profile_id: UUID | None = None,
    profile_ids: set[UUID] | None = None,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    """Return every scheduled dose in the window with its recorded outcome."""

    moment = now or datetime.now(UTC)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.status == "active",
    )
    if profile_id is not None:
        statement = statement.where(Regimen.profile_id == profile_id)
    if profile_ids is not None:
        if not profile_ids:
            return []
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    regimens = list(session.scalars(statement))
    if not regimens:
        return []

    events_by_occurrence = _events_by_occurrence(session, household_id, regimens)

    scheduled: list[ScheduledDose] = []
    for regimen in regimens:
        for occurrence in occurrences_for_regimen(regimen, window_start, window_end):
            event = events_by_occurrence.get(occurrence.occurrence_id)
            scheduled.append(
                ScheduledDose(
                    occurrence=occurrence,
                    regimen=regimen,
                    profile=regimen.profile,
                    medication=regimen.medication,
                    status=_status_for(occurrence, event, moment),
                    recorded_action=event.action if event else None,
                    recorded_at=event.recorded_at if event else None,
                )
            )

    scheduled.sort(key=lambda item: (item.occurrence.scheduled_at, item.profile.display_name))
    return scheduled


def _events_by_occurrence(
    session: Session, household_id: UUID, regimens: list[Regimen]
) -> dict[UUID, DoseEvent]:
    events = session.scalars(
        select(DoseEvent).where(
            DoseEvent.household_id == household_id,
            DoseEvent.regimen_id.in_([regimen.id for regimen in regimens]),
        )
    )
    # A later correction for the same occurrence wins.
    latest: dict[UUID, DoseEvent] = {}
    for event in events:
        existing = latest.get(event.occurrence_id)
        if existing is None or event.recorded_at > existing.recorded_at:
            latest[event.occurrence_id] = event
    return latest


def _status_for(occurrence: Occurrence, event: DoseEvent | None, moment: datetime) -> str:
    if event is not None:
        return event.action
    if occurrence.scheduled_at > moment:
        return "upcoming"
    if moment - occurrence.scheduled_at <= DUE_GRACE:
        return "due"
    return "overdue"


def check_prn(
    session: Session,
    regimen: Regimen,
    requested_at: datetime,
) -> PrnDecision:
    """Evaluate a PRN regimen's prescriber-entered limits."""

    rule = parse_schedule_rule(regimen.schedule_rule)
    if not isinstance(rule, PrnScheduleRule):
        raise ServiceError("regimen is not an as-needed (PRN) schedule")

    prior = session.scalars(
        select(DoseEvent.occurred_at).where(
            DoseEvent.household_id == regimen.household_id,
            DoseEvent.regimen_id == regimen.id,
            DoseEvent.action == "taken",
        )
    )
    return evaluate_prn_policy(rule.to_domain(), list(prior), requested_at)


def record_dose(
    session: Session,
    *,
    household_id: UUID,
    actor_account_id: UUID | None,
    regimen: Regimen,
    occurrence_id: UUID,
    action: str,
    occurred_at: datetime,
    device_id: UUID,
    device_sequence: int,
    note: str | None = None,
) -> RecordedDose:
    """Record a dose action and, for a confirmed dose, consume stock.

    Idempotent on ``(household_id, device_id, device_sequence)`` so an offline
    client replaying its outbox cannot double-log a dose.
    """

    existing = session.scalar(
        select(DoseEvent).where(
            DoseEvent.household_id == household_id,
            DoseEvent.device_id == device_id,
            DoseEvent.device_sequence == device_sequence,
        )
    )
    if existing is not None:
        return RecordedDose(event=existing, inventory_applied=False, duplicate=True)

    if action == "taken":
        rule = parse_schedule_rule(regimen.schedule_rule)
        if isinstance(rule, PrnScheduleRule):
            decision = evaluate_prn_policy(
                rule.to_domain(),
                list(
                    session.scalars(
                        select(DoseEvent.occurred_at).where(
                            DoseEvent.household_id == household_id,
                            DoseEvent.regimen_id == regimen.id,
                            DoseEvent.action == "taken",
                        )
                    )
                ),
                occurred_at,
            )
            if not decision.permitted:
                next_at = (
                    decision.next_permitted_at.isoformat()
                    if decision.next_permitted_at
                    else "unknown"
                )
                raise ServiceError(
                    "this dose exceeds the recorded as-needed limit "
                    f"({decision.reason}); next permitted at {next_at}",
                    status_code=409,
                )

    event = DoseEvent(
        household_id=household_id,
        profile_id=regimen.profile_id,
        regimen_id=regimen.id,
        occurrence_id=occurrence_id,
        action=action,
        occurred_at=occurred_at,
        recorded_at=datetime.now(UTC),
        recorded_by=actor_account_id,
        device_id=device_id,
        device_sequence=device_sequence,
        note=note,
    )
    session.add(event)
    session.flush()

    inventory_applied = False
    if action == "taken":
        inventory_applied = _consume_for_dose(session, household_id, regimen, event)

    session.add(
        AuditEvent(
            household_id=household_id,
            actor_account_id=actor_account_id,
            event_type="dose.recorded",
            target_type="dose_event",
            target_id=event.id,
            details={
                "action": action,
                "regimen_id": str(regimen.id),
                "inventory_applied": inventory_applied,
            },
        )
    )
    return RecordedDose(event=event, inventory_applied=inventory_applied, duplicate=False)


def _consume_for_dose(
    session: Session,
    household_id: UUID,
    regimen: Regimen,
    event: DoseEvent,
) -> bool:
    """Decrement stock FEFO for a confirmed dose.

    A stock shortfall does not fail the request. The person took the medicine;
    refusing to record that because our count is stale would lose the clinically
    important fact and leave the log wrong. The dose is recorded and inventory
    is flagged as not applied so the household can reconcile.
    """

    lots = list(
        session.scalars(
            select(StockLot).where(
                StockLot.household_id == household_id,
                StockLot.medication_id == regimen.medication_id,
                StockLot.quantity > 0,
            )
        )
    )
    if not lots:
        return False

    graph = conversion_graph(regimen.medication)
    domain_lots = [
        DomainStockLot(
            lot_id=lot.id,
            quantity=lot.quantity,
            unit=lot.canonical_unit,
            expires_on=lot.expires_on,
            acquired_on=lot.acquired_on,
        )
        for lot in lots
    ]

    try:
        result = consume_confirmed_dose(
            domain_lots,
            regimen.dose_quantity,
            regimen.dose_unit,
            graph,
            as_of=event.occurred_at.date(),
        )
    except (InsufficientStockError, ValueError):
        return False

    by_id = {lot.id: lot for lot in lots}
    quantity_before = {lot.id: lot.quantity for lot in lots}
    for updated in result.lots:
        by_id[updated.lot_id].quantity = updated.quantity
    for consumption in result.consumed:
        session.add(
            InventoryTransaction(
                household_id=household_id,
                stock_lot_id=consumption.lot_id,
                actor_account_id=event.recorded_by,
                dose_event_id=event.id,
                transaction_type="consume",
                quantity_delta=-consumption.quantity,
                canonical_unit=consumption.unit,
                quantity_before=quantity_before[consumption.lot_id],
                quantity_after=by_id[consumption.lot_id].quantity,
                note=event.note,
                occurred_at=event.occurred_at,
            )
        )
    return True


def projected_daily_use(
    session: Session,
    household_id: UUID,
    medication_id: UUID,
    *,
    profile_ids: set[UUID] | None = None,
) -> Decimal:
    """Daily consumption implied by active regimens over a representative week.

    Derived from the schedule, never from a guess, so a forecast always traces
    back to something the household entered.
    """

    now = datetime.now(UTC)
    window_end = now + timedelta(days=7)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.medication_id == medication_id,
        Regimen.status == "active",
    )
    if profile_ids is not None:
        if not profile_ids:
            return Decimal(0)
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    regimens = list(session.scalars(statement))

    total = Decimal(0)
    for regimen in regimens:
        occurrences = occurrences_for_regimen(regimen, now, window_end)
        total += regimen.dose_quantity * Decimal(len(occurrences))
    return total / Decimal(7)


def forecast_medication(
    session: Session,
    household_id: UUID,
    medication: Medication,
    *,
    expiry_warning_days: int = 30,
    as_of: datetime | None = None,
    profile_ids: set[UUID] | None = None,
) -> dict[str, Any]:
    moment = as_of or datetime.now(UTC)
    lots = list(
        session.scalars(
            select(StockLot).where(
                StockLot.household_id == household_id,
                StockLot.medication_id == medication.id,
            )
        )
    )
    domain_lots = [
        DomainStockLot(
            lot_id=lot.id,
            quantity=lot.quantity,
            unit=lot.canonical_unit,
            expires_on=lot.expires_on,
            acquired_on=lot.acquired_on,
        )
        for lot in lots
    ]
    daily = projected_daily_use(session, household_id, medication.id, profile_ids=profile_ids)

    try:
        result = forecast_runout(
            domain_lots,
            daily,
            medication.canonical_unit,
            conversion_graph(medication),
            as_of=moment,
            expiry_warning_days=expiry_warning_days,
        )
    except ValueError as error:
        raise ServiceError(str(error)) from error

    return {
        "medication_id": medication.id,
        "usable_quantity": result.usable_quantity,
        "unit": result.unit,
        "projected_daily_use": result.projected_daily_use,
        "days_remaining": result.days_remaining,
        "projected_runout_at": result.projected_runout_at,
        "expired_lot_ids": list(result.expired_lot_ids),
        "expiring_lot_ids": list(result.expiring_lot_ids),
        "disclaimer": NOT_MEDICAL_ADVICE,
    }


def record_audit(
    session: Session,
    household_id: UUID,
    actor_account_id: UUID | None,
    event_type: str,
    target_type: str | None = None,
    target_id: UUID | None = None,
    details: dict[str, Any] | None = None,
    *,
    security_mandatory: bool = False,
) -> None:
    session.add(
        AuditEvent(
            household_id=household_id,
            actor_account_id=actor_account_id,
            event_type=event_type,
            target_type=target_type,
            target_id=target_id,
            security_mandatory=security_mandatory,
            details=details or {},
        )
    )
