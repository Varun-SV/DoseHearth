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
    post_horizon_daily_use_contributions: (
        Sequence[tuple[datetime, Decimal]] | None
    ) = None,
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
    for stock nothing will ever consume. Explicit finite events may extend
    beyond ``scheduled_horizon_end``; when an unbounded schedule also exists,
    its post-horizon rate is applied between those events instead of replacing
    or double-counting them. Callers with independently starting unbounded
    schedules can pass ``post_horizon_daily_use_contributions`` as
    ``(starts_at, daily_rate)`` pairs so each rate begins only when its regimen
    becomes active.
    """

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if projected_daily_use < 0:
        raise ValueError("projected_daily_use cannot be negative")
    if expiry_warning_days < 0:
        raise ValueError("expiry_warning_days cannot be negative")
    if (
        post_horizon_daily_use_contributions is not None
        and post_horizon_daily_use is not None
    ):
        raise ValueError(
            "post_horizon_daily_use and its contributions are mutually exclusive"
        )
    if post_horizon_daily_use_contributions is None:
        tail_rate = (
            projected_daily_use
            if post_horizon_daily_use is None
            else post_horizon_daily_use
        )
        if tail_rate < 0:
            raise ValueError("post_horizon_daily_use cannot be negative")
    else:
        tail_rate = Decimal(0)
    if scheduled_horizon_end is not None and (
        scheduled_horizon_end.tzinfo is None or scheduled_horizon_end < as_of
    ):
        raise ValueError("scheduled_horizon_end must be aware and at or after as_of")
    if post_horizon_daily_use_contributions is not None:
        if scheduled_horizon_end is None:
            raise ValueError(
                "post_horizon_daily_use_contributions require scheduled_horizon_end"
            )
        for starts_at, rate in post_horizon_daily_use_contributions:
            if starts_at.tzinfo is None or starts_at.utcoffset() is None:
                raise ValueError("post-horizon contribution starts must be aware")
            if starts_at < scheduled_horizon_end:
                raise ValueError(
                    "post-horizon contribution starts cannot precede the horizon"
                )
            if rate < 0:
                raise ValueError(
                    "post-horizon contribution rates cannot be negative"
                )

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
        # Consume exactly as the real, possibly nonuniform, schedule would.
        # Events at or beyond the ordinary projection horizon are finite,
        # explicitly known schedule entries; an unbounded schedule's flat
        # tail is interleaved between them below.
        remaining = {
            lot.lot_id: conversions.convert(lot.quantity, lot.unit, unit) for lot in lots
        }
        ordered_lots = sorted(lots, key=_fefo_key)
        exhausted_at: datetime | None = None
        if scheduled_horizon_end is None:
            horizon_events = events
            finite_future_events: list[tuple[datetime, Decimal]] = []
        else:
            horizon_events = [
                item for item in events if item[0] < scheduled_horizon_end
            ]
            finite_future_events = [
                item for item in events if item[0] >= scheduled_horizon_end
            ]
        for occurred_at, quantity in horizon_events:
            if not _consume_scheduled_quantity(
                ordered_lots,
                remaining,
                quantity,
                occurred_at,
                zone=as_of.tzinfo,
            ):
                exhausted_at = occurred_at
                break

        tail_cursor = (
            scheduled_horizon_end
            or (horizon_events[-1][0] if horizon_events else as_of)
        ).astimezone(UTC)
        active_tail_rate = (
            tail_rate
            if post_horizon_daily_use_contributions is None
            and schedule_continues_beyond_events
            else Decimal(0)
        )
        activation_rates: dict[datetime, Decimal] = {}
        if post_horizon_daily_use_contributions is not None:
            for starts_at, rate in post_horizon_daily_use_contributions:
                if rate <= 0:
                    continue
                instant = starts_at.astimezone(UTC)
                activation_rates[instant] = (
                    activation_rates.get(instant, Decimal(0)) + rate
                )

        finite_quantities: dict[datetime, list[Decimal]] = {}
        for occurred_at, quantity in finite_future_events:
            instant = occurred_at.astimezone(UTC)
            finite_quantities.setdefault(instant, []).append(quantity)

        future_boundaries = sorted(activation_rates.keys() | finite_quantities.keys())
        if exhausted_at is None:
            for boundary in future_boundaries:
                if active_tail_rate > 0 and tail_cursor < boundary:
                    exhausted_at = _consume_flat_rate_until(
                        ordered_lots,
                        remaining,
                        active_tail_rate,
                        tail_cursor,
                        boundary,
                        zone=as_of.tzinfo,
                    )
                    if exhausted_at is not None:
                        break

                active_tail_rate += activation_rates.get(boundary, Decimal(0))
                for quantity in finite_quantities.get(boundary, ()):
                    if not _consume_scheduled_quantity(
                        ordered_lots,
                        remaining,
                        quantity,
                        boundary,
                        zone=as_of.tzinfo,
                    ):
                        exhausted_at = boundary
                        break
                if exhausted_at is not None:
                    break
                tail_cursor = boundary

        if exhausted_at is not None:
            days_remaining = _timedelta_days(
                exhausted_at.astimezone(UTC) - as_of.astimezone(UTC)
            )
            runout_at = exhausted_at.astimezone(UTC)
        elif active_tail_rate == 0 or not schedule_continues_beyond_events:
            # Every known event was covered without exhausting stock, and
            # either nothing further is scheduled or the schedule itself
            # ended within the events' own horizon -- no known future
            # consumption remains to run the stock out.
            days_remaining = None
            runout_at = None
        else:
            # The known events were cut off by their own projection horizon,
            # not because the schedule ended; extend the forecast at the
            # active flat rate from where they leave off.
            tail_start = tail_cursor
            tail_lots = [
                replace(
                    lot,
                    quantity=conversions.convert(
                        remaining[lot.lot_id], unit, lot.unit
                    ),
                )
                for lot in ordered_lots
                if remaining[lot.lot_id] > 0
            ]
            tail_elapsed = _flat_rate_elapsed_days(
                tail_lots,
                active_tail_rate,
                unit,
                conversions,
                tail_start,
                zone=as_of.tzinfo,
            )
            offset = _timedelta_days(
                tail_start.astimezone(UTC) - as_of.astimezone(UTC)
            )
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


def _consume_scheduled_quantity(
    ordered_lots: list[StockLot],
    remaining: dict[UUID, Decimal],
    quantity: Decimal,
    occurred_at: datetime,
    *,
    zone: TzInfo,
) -> bool:
    day = occurred_at.astimezone(zone).date()
    usable = [
        lot
        for lot in ordered_lots
        if lot.is_usable_on(day) and remaining[lot.lot_id] > 0
    ]
    available = sum((remaining[lot.lot_id] for lot in usable), start=Decimal(0))
    if available < quantity:
        return False
    need = quantity
    for lot in usable:
        if need <= 0:
            break
        take = min(need, remaining[lot.lot_id])
        remaining[lot.lot_id] -= take
        need -= take
    return True


def _consume_flat_rate_until(
    ordered_lots: list[StockLot],
    remaining: dict[UUID, Decimal],
    rate: Decimal,
    start: datetime,
    end: datetime,
    *,
    zone: TzInfo,
) -> datetime | None:
    """Apply an unbounded schedule's flat tail until one finite event.

    Returns the instant stock becomes unavailable, or ``None`` when the
    interval is fully covered. Quantities stay in the forecast's canonical
    unit, and expired remnants are discarded at household-local midnight.
    """

    cursor = start.astimezone(UTC)
    boundary = end.astimezone(UTC)
    while cursor < boundary:
        current_date = cursor.astimezone(zone).date()
        lot = next(
            (
                candidate
                for candidate in ordered_lots
                if candidate.is_usable_on(current_date)
                and remaining[candidate.lot_id] > 0
            ),
            None,
        )
        if lot is None:
            return cursor
        available = remaining[lot.lot_id]
        depletion = cursor + timedelta(days=float(available / rate))
        expiry = (
            datetime.combine(lot.expires_on + timedelta(days=1), time.min, tzinfo=zone)
            .astimezone(UTC)
            if lot.expires_on is not None
            else None
        )
        stop = min(boundary, depletion, expiry or boundary)
        consumed = rate * _timedelta_days(stop - cursor)
        remaining[lot.lot_id] = max(Decimal(0), available - consumed)
        cursor = stop
        if cursor >= boundary:
            return None
        if expiry is not None and cursor >= expiry:
            remaining[lot.lot_id] = Decimal(0)
    return None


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
