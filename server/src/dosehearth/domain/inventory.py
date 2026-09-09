from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from datetime import tzinfo as TzInfo
from decimal import Decimal
from uuid import UUID


class ConversionError(ValueError):
    pass


class InsufficientStockError(ValueError):
    def __init__(self, requested: Decimal, available: Decimal, unit: str) -> None:
        self.requested = requested
        self.available = available
        self.unit = unit
        super().__init__(f"requested {requested} {unit}, only {available} {unit} is available")


@dataclass(frozen=True, slots=True)
class UnitConversion:
    from_unit: str
    to_unit: str
    multiplier: Decimal

    def __post_init__(self) -> None:
        if not self.from_unit or not self.to_unit:
            raise ValueError("conversion units cannot be empty")
        if self.multiplier <= 0:
            raise ValueError("conversion multiplier must be positive")


class ConversionGraph:
    """Medication-specific packaging and dose-unit conversion graph."""

    def __init__(self, conversions: list[UnitConversion] | None = None) -> None:
        self._edges: dict[str, list[tuple[str, Decimal]]] = {}
        for conversion in conversions or []:
            self.add(conversion)

    def add(self, conversion: UnitConversion) -> None:
        self._edges.setdefault(conversion.from_unit, []).append(
            (conversion.to_unit, conversion.multiplier)
        )
        self._edges.setdefault(conversion.to_unit, []).append(
            (conversion.from_unit, Decimal(1) / conversion.multiplier)
        )

    def factor(self, from_unit: str, to_unit: str) -> Decimal:
        if from_unit == to_unit:
            return Decimal(1)

        queue: deque[tuple[str, Decimal]] = deque([(from_unit, Decimal(1))])
        visited = {from_unit}
        while queue:
            unit, factor = queue.popleft()
            for neighbor, multiplier in self._edges.get(unit, []):
                if neighbor in visited:
                    continue
                next_factor = factor * multiplier
                if neighbor == to_unit:
                    return next_factor
                visited.add(neighbor)
                queue.append((neighbor, next_factor))
        raise ConversionError(f"no conversion path from {from_unit!r} to {to_unit!r}")

    def convert(self, amount: Decimal, from_unit: str, to_unit: str) -> Decimal:
        return amount * self.factor(from_unit, to_unit)


@dataclass(frozen=True, slots=True)
class StockLot:
    lot_id: UUID
    quantity: Decimal
    unit: str
    expires_on: date | None = None
    acquired_on: date | None = None

    def __post_init__(self) -> None:
        if self.quantity < 0:
            raise ValueError("stock quantity cannot be negative")
        if not self.unit:
            raise ValueError("stock unit cannot be empty")

    def is_usable_on(self, on_date: date) -> bool:
        return self.expires_on is None or self.expires_on >= on_date


@dataclass(frozen=True, slots=True)
class LotConsumption:
    lot_id: UUID
    quantity: Decimal
    unit: str


@dataclass(frozen=True, slots=True)
class ConsumptionResult:
    lots: tuple[StockLot, ...]
    consumed: tuple[LotConsumption, ...]


@dataclass(frozen=True, slots=True)
class RunoutForecast:
    usable_quantity: Decimal
    unit: str
    projected_daily_use: Decimal
    days_remaining: Decimal | None
    projected_runout_at: datetime | None
    expired_lot_ids: tuple[UUID, ...]
    expiring_lot_ids: tuple[UUID, ...]


def consume_confirmed_dose(
    lots: list[StockLot],
    amount: Decimal,
    unit: str,
    conversions: ConversionGraph,
    *,
    as_of: date,
) -> ConsumptionResult:
    """Consume FEFO stock after a dose has been explicitly confirmed."""

    if amount <= 0:
        raise ValueError("consumption amount must be positive")

    available = sum(
        (
            conversions.convert(lot.quantity, lot.unit, unit)
            for lot in lots
            if lot.is_usable_on(as_of)
        ),
        start=Decimal(0),
    )
    if available < amount:
        raise InsufficientStockError(amount, available, unit)

    remaining = amount
    updated = {lot.lot_id: lot for lot in lots}
    consumed: list[LotConsumption] = []
    usable = sorted(
        (lot for lot in lots if lot.is_usable_on(as_of) and lot.quantity > 0),
        key=_fefo_key,
    )

    for lot in usable:
        if remaining <= 0:
            break
        available_in_requested_unit = conversions.convert(lot.quantity, lot.unit, unit)
        take_in_requested_unit = min(remaining, available_in_requested_unit)
        take_in_lot_unit = conversions.convert(take_in_requested_unit, unit, lot.unit)
        updated[lot.lot_id] = replace(lot, quantity=lot.quantity - take_in_lot_unit)
        consumed.append(
            LotConsumption(
                lot_id=lot.lot_id,
                quantity=take_in_lot_unit,
                unit=lot.unit,
            )
        )
        remaining -= take_in_requested_unit

    return ConsumptionResult(
        lots=tuple(updated[lot.lot_id] for lot in lots),
        consumed=tuple(consumed),
    )


def forecast_runout(
    lots: list[StockLot],
    projected_daily_use: Decimal,
    unit: str,
    conversions: ConversionGraph,
    *,
    as_of: datetime,
    expiry_warning_days: int = 30,
    scheduled_consumption: Sequence[tuple[datetime, Decimal]] = (),
    schedule_continues_beyond_events: bool = True,
    post_horizon_daily_use: Decimal | None = None,
    scheduled_horizon_end: datetime | None = None,
) -> RunoutForecast:
    """Project when usable stock runs out.

    ``projected_daily_use`` is a flat rate, used directly when
    ``scheduled_consumption`` is empty and as the extrapolated rate for any
    stretch beyond it. A taper or front-loaded schedule doses unevenly across
    a horizon, so flattening it into one average and applying that evenly
    for the whole forecast can put the runout date wildly off; passing the
    actual dose events in ``scheduled_consumption`` (sorted or not, each a
    UTC-aware ``occurred_at``/canonical-quantity pair at or after ``as_of``)
    consumes stock exactly as the real schedule would, falling back to the
    flat rate only once those events are exhausted -- but only when
    ``schedule_continues_beyond_events`` says the schedule was merely cut off
    by the events' own projection horizon. A schedule that has genuinely
    finished within that horizon (specific dates, a taper, an
    ``active_until``) must not have its silence mistaken for "more to come":
    pass False so the forecast stops instead of inventing a later runout
    for stock nothing will ever consume.
    """

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if projected_daily_use < 0:
        raise ValueError("projected_daily_use cannot be negative")
    if expiry_warning_days < 0:
        raise ValueError("expiry_warning_days cannot be negative")
    tail_rate = projected_daily_use if post_horizon_daily_use is None else post_horizon_daily_use
    if tail_rate < 0:
        raise ValueError("post_horizon_daily_use cannot be negative")
    if scheduled_horizon_end is not None and (
        scheduled_horizon_end.tzinfo is None or scheduled_horizon_end < as_of
    ):
        raise ValueError("scheduled_horizon_end must be aware and at or after as_of")

    current_date = as_of.date()
    expired = tuple(lot.lot_id for lot in lots if not lot.is_usable_on(current_date))
    warning_date = current_date + timedelta(days=expiry_warning_days)
    expiring = tuple(
        lot.lot_id
        for lot in lots
        if lot.expires_on is not None and current_date <= lot.expires_on <= warning_date
    )
    usable_quantity = sum(
        (
            conversions.convert(lot.quantity, lot.unit, unit)
            for lot in lots
            if lot.is_usable_on(current_date)
        ),
        start=Decimal(0),
    )

    events = sorted(
        (
            (occurred_at, quantity)
            for occurred_at, quantity in scheduled_consumption
            if quantity > 0 and occurred_at >= as_of
        ),
        key=lambda item: item[0],
    )

    if not events and scheduled_horizon_end is None:
        if projected_daily_use == 0:
            days_remaining = None
            runout_at = None
        else:
            days_remaining = _flat_rate_elapsed_days(
                lots, projected_daily_use, unit, conversions, as_of, zone=as_of.tzinfo
            )
            runout_at = as_of.astimezone(UTC) + timedelta(days=float(days_remaining))
    else:
        # Consume exactly as the real, possibly nonuniform, schedule would:
        # walk the known dose events in order, taking each one from usable
        # stock in FEFO order the instant it is due.
        remaining = {
            lot.lot_id: conversions.convert(lot.quantity, lot.unit, unit) for lot in lots
        }
        ordered_lots = sorted(lots, key=_fefo_key)
        exhausted_at: datetime | None = None
        for occurred_at, quantity in events:
            day = occurred_at.astimezone(as_of.tzinfo).date()
            usable = [
                lot
                for lot in ordered_lots
                if lot.is_usable_on(day) and remaining[lot.lot_id] > 0
            ]
            available = sum((remaining[lot.lot_id] for lot in usable), start=Decimal(0))
            if available < quantity:
                exhausted_at = occurred_at
                break
            need = quantity
            for lot in usable:
                if need <= 0:
                    break
                take = min(need, remaining[lot.lot_id])
                remaining[lot.lot_id] -= take
                need -= take

        if exhausted_at is not None:
            days_remaining = _timedelta_days(
                exhausted_at.astimezone(UTC) - as_of.astimezone(UTC)
            )
            runout_at = exhausted_at.astimezone(UTC)
        elif tail_rate == 0 or not schedule_continues_beyond_events:
            # Every known event was covered without exhausting stock, and
            # either nothing further is scheduled or the schedule itself
            # ended within the events' own horizon -- no known future
            # consumption remains to run the stock out.
            days_remaining = None
            runout_at = None
        else:
            # The known events were cut off by their own projection horizon,
            # not because the schedule ended; extend the forecast at the
            # flat rate from where they leave off.
            tail_start = scheduled_horizon_end or events[-1][0]
            tail_lots = [
                replace(lot, quantity=conversions.convert(remaining[lot.lot_id], unit, lot.unit))
                for lot in ordered_lots
                if remaining[lot.lot_id] > 0
            ]
            tail_elapsed = _flat_rate_elapsed_days(
                tail_lots, tail_rate, unit, conversions, tail_start, zone=as_of.tzinfo
            )
            offset = _timedelta_days(tail_start.astimezone(UTC) - as_of.astimezone(UTC))
            days_remaining = offset + tail_elapsed
            runout_at = as_of.astimezone(UTC) + timedelta(days=float(days_remaining))

    return RunoutForecast(
        usable_quantity=usable_quantity,
        unit=unit,
        projected_daily_use=projected_daily_use,
        days_remaining=days_remaining,
        projected_runout_at=runout_at,
        expired_lot_ids=expired,
        expiring_lot_ids=expiring,
    )


def _flat_rate_elapsed_days(
    lots: list[StockLot],
    rate: Decimal,
    unit: str,
    conversions: ConversionGraph,
    start: datetime,
    *,
    zone: TzInfo,
) -> Decimal:
    """Days from ``start`` to consume all usable stock at a constant rate.

    Consumes continuously in FEFO order. A dated lot remains usable only
    until the end of its expiry date in the household's own local timezone
    (``zone``), not ``start``'s: ``start`` may be a UTC dose-event instant
    (the tail of a nonuniform schedule resumes from the last known event,
    which carries whatever timezone it was recorded in) rather than the
    household-local instant the top-level forecast is anchored to, and a
    whole-day calculation in the wrong zone would give a lot expiring today
    hours more or less than it actually has.
    """

    current_date = start.astimezone(zone).date()
    elapsed = Decimal(0)
    for lot in sorted(
        (item for item in lots if item.is_usable_on(current_date)),
        key=_fefo_key,
    ):
        quantity = conversions.convert(lot.quantity, lot.unit, unit)
        if quantity <= 0:
            continue
        if lot.expires_on is None:
            elapsed += quantity / rate
            continue

        expiry_boundary = datetime.combine(
            lot.expires_on + timedelta(days=1),
            time.min,
            tzinfo=zone,
        )
        remaining_until_expiry = expiry_boundary.astimezone(UTC) - start.astimezone(UTC)
        usable_days = max(Decimal(0), _timedelta_days(remaining_until_expiry))
        if elapsed >= usable_days:
            continue
        consumable_before_expiry = (usable_days - elapsed) * rate
        if quantity <= consumable_before_expiry:
            elapsed += quantity / rate
        else:
            elapsed = usable_days

    return elapsed


def _timedelta_days(value: timedelta) -> Decimal:
    microseconds = (
        ((value.days * 86_400) + value.seconds) * 1_000_000
        + value.microseconds
    )
    return Decimal(microseconds) / Decimal(86_400_000_000)


def _fefo_key(lot: StockLot) -> tuple[date, date, str]:
    return (
        lot.expires_on or date.max,
        lot.acquired_on or date.max,
        str(lot.lot_id),
    )
