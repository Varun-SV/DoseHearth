from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest import TestCase
from uuid import UUID
from zoneinfo import ZoneInfo

from dosehearth.domain.inventory import (
    ConversionGraph,
    InsufficientStockError,
    StockLot,
    UnitConversion,
    consume_confirmed_dose,
    forecast_runout,
)

LOT_A = UUID("02fa2356-e95c-43fd-b38d-a3facaf4e7a1")
LOT_B = UUID("64020f4c-c3d1-472b-aa50-3f90682967cc")


class ConversionTests(TestCase):
    def setUp(self) -> None:
        self.graph = ConversionGraph(
            [
                UnitConversion("box", "strip", Decimal("10")),
                UnitConversion("strip", "tablet", Decimal("10")),
            ]
        )

    def test_nested_packaging_converts_in_both_directions(self) -> None:
        self.assertEqual(self.graph.convert(Decimal("2"), "box", "tablet"), Decimal("200"))
        self.assertEqual(self.graph.convert(Decimal("50"), "tablet", "strip"), Decimal("5"))


class ConsumptionTests(TestCase):
    def setUp(self) -> None:
        self.graph = ConversionGraph(
            [UnitConversion("strip", "tablet", Decimal("10"))]
        )
        self.lots = [
            StockLot(LOT_A, Decimal("1"), "strip", expires_on=date(2026, 8, 20)),
            StockLot(LOT_B, Decimal("12"), "tablet", expires_on=date(2027, 1, 1)),
        ]

    def test_confirmed_dose_consumes_earliest_expiry_first(self) -> None:
        result = consume_confirmed_dose(
            self.lots,
            Decimal("12"),
            "tablet",
            self.graph,
            as_of=date(2026, 8, 1),
        )
        self.assertEqual(result.lots[0].quantity, Decimal("0"))
        self.assertEqual(result.lots[1].quantity, Decimal("10"))
        self.assertEqual([entry.lot_id for entry in result.consumed], [LOT_A, LOT_B])

    def test_expired_stock_is_not_consumed(self) -> None:
        with self.assertRaises(InsufficientStockError):
            consume_confirmed_dose(
                self.lots,
                Decimal("13"),
                "tablet",
                self.graph,
                as_of=date(2027, 2, 1),
            )

    def test_input_lots_are_not_mutated(self) -> None:
        consume_confirmed_dose(
            self.lots,
            Decimal("2"),
            "tablet",
            self.graph,
            as_of=date(2026, 8, 1),
        )
        self.assertEqual(self.lots[0].quantity, Decimal("1"))


class ForecastTests(TestCase):
    def test_forecast_uses_regimen_daily_quantity(self) -> None:
        graph = ConversionGraph([UnitConversion("strip", "tablet", Decimal("10"))])
        result = forecast_runout(
            [StockLot(LOT_A, Decimal("1.2"), "strip", expires_on=date(2026, 8, 20))],
            Decimal("2"),
            "tablet",
            graph,
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
        )
        self.assertEqual(result.usable_quantity, Decimal("12.0"))
        self.assertEqual(result.days_remaining, Decimal("6.0"))
        self.assertEqual(result.projected_runout_at, datetime(2026, 8, 7, tzinfo=UTC))
        self.assertEqual(result.expiring_lot_ids, (LOT_A,))

    def test_zero_daily_use_has_no_runout_date(self) -> None:
        result = forecast_runout(
            [StockLot(LOT_A, Decimal("100"), "mL")],
            Decimal("0"),
            "mL",
            ConversionGraph(),
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
        )
        self.assertIsNone(result.days_remaining)
        self.assertIsNone(result.projected_runout_at)

    def test_future_expiry_removes_unconsumed_stock_from_runout(self) -> None:
        result = forecast_runout(
            [
                StockLot(LOT_A, Decimal("99"), "tablet", expires_on=date(2026, 8, 2)),
                StockLot(LOT_B, Decimal("1"), "tablet"),
            ],
            Decimal("1"),
            "tablet",
            ConversionGraph(),
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
        )
        # Only two daily doses can be taken from the expiring lot before the
        # unused remainder expires, followed by the one non-expiring tablet.
        self.assertEqual(result.usable_quantity, Decimal("100"))
        self.assertEqual(result.days_remaining, Decimal("3"))
        self.assertEqual(result.projected_runout_at, datetime(2026, 8, 4, tzinfo=UTC))

    def test_expiry_capacity_is_measured_from_the_actual_as_of_time(self) -> None:
        """A lot expiring "today" only has however much of today is left,
        not a full 24 hours: running the forecast at 18:00 leaves 6 hours
        (0.25 days) of usable capacity, not the whole day a whole-day
        subtraction would credit it."""

        result = forecast_runout(
            [StockLot(LOT_A, Decimal("2"), "tablet", expires_on=date(2026, 8, 1))],
            Decimal("4"),
            "tablet",
            ConversionGraph(),
            as_of=datetime(2026, 8, 1, 18, 0, tzinfo=UTC),
        )
        # At 4/day, only 1 of the 2 tablets can be consumed in the 6 hours
        # left before the lot expires; the runout must land at the expiry
        # boundary itself rather than crediting a full day's consumption.
        self.assertEqual(result.days_remaining, Decimal("0.25"))
        self.assertEqual(result.projected_runout_at, datetime(2026, 8, 2, 0, 0, tzinfo=UTC))

    def test_tail_extrapolation_expires_a_lot_at_household_local_midnight(self) -> None:
        # as_of is household-local (Asia/Dhaka, a fixed UTC+06:00 zone); the
        # one known dose event is expressed with a UTC tzinfo, exactly like a
        # real occurrence.scheduled_at coming out of the scheduling domain,
        # so the tail extrapolation resumes from a UTC-tagged instant even
        # though the household itself is not in UTC.
        home_zone = ZoneInfo("Asia/Dhaka")
        as_of = datetime(2026, 8, 1, 18, 0, tzinfo=home_zone)
        event_instant = as_of.astimezone(UTC)
        result = forecast_runout(
            [
                StockLot(LOT_A, Decimal("20"), "tablet", expires_on=date(2026, 8, 2)),
                StockLot(LOT_B, Decimal("100"), "tablet"),
            ],
            Decimal("10"),
            "tablet",
            ConversionGraph(),
            as_of=as_of,
            scheduled_consumption=[(event_instant, Decimal("1"))],
            schedule_continues_beyond_events=True,
        )
        # LOT_A expires at the end of 2026-08-02 in the household's own
        # timezone (2026-08-03T00:00+06:00 = 2026-08-02T18:00Z), 1.25 days
        # after the event at 2026-08-01T12:00Z. Only 12.5 of its remaining 19
        # tablets can be taken before it expires, so it contributes exactly
        # 1.25 days regardless of its own unconsumed remainder; the flat
        # non-expiring LOT_B then covers the other 10 days at 10/day.
        #
        # Computing the expiry boundary in UTC instead (the bug) would give
        # 2026-08-03T00:00Z -- 1.5 days out -- and a runout 6 hours later.
        self.assertEqual(result.days_remaining, Decimal("11.25"))
        self.assertEqual(
            result.projected_runout_at, datetime(2026, 8, 12, 18, 0, tzinfo=UTC)
        )

    def test_tail_rate_is_interleaved_with_a_known_finite_event(self) -> None:
        as_of = datetime(2026, 8, 1, tzinfo=UTC)
        result = forecast_runout(
            [StockLot(LOT_A, Decimal("3"), "tablet")],
            Decimal("0"),
            "tablet",
            ConversionGraph(),
            as_of=as_of,
            scheduled_consumption=[
                (as_of + timedelta(days=20), Decimal("1")),
            ],
            schedule_continues_beyond_events=True,
            post_horizon_daily_use=Decimal("0.1"),
            scheduled_horizon_end=as_of + timedelta(days=10),
        )

        self.assertEqual(result.days_remaining, Decimal("30"))
        self.assertEqual(
            result.projected_runout_at,
            as_of + timedelta(days=30),
        )

    def test_delayed_tail_is_interleaved_with_finite_events(self) -> None:
        as_of = datetime(2026, 8, 1, tzinfo=UTC)
        result = forecast_runout(
            [StockLot(LOT_A, Decimal("3"), "tablet")],
            Decimal("0"),
            "tablet",
            ConversionGraph(),
            as_of=as_of,
            scheduled_consumption=[
                (as_of + timedelta(days=15), Decimal("1")),
                (as_of + timedelta(days=25), Decimal("1")),
            ],
            schedule_continues_beyond_events=True,
            post_horizon_daily_use_contributions=[
                (as_of + timedelta(days=20), Decimal("0.1")),
            ],
            scheduled_horizon_end=as_of + timedelta(days=10),
        )

        self.assertEqual(result.days_remaining, Decimal("30"))
        self.assertEqual(
            result.projected_runout_at,
            as_of + timedelta(days=30),
        )

    def test_staggered_tail_contributions_activate_independently(self) -> None:
        as_of = datetime(2026, 8, 1, tzinfo=UTC)
        result = forecast_runout(
            [StockLot(LOT_A, Decimal("3"), "tablet")],
            Decimal("0"),
            "tablet",
            ConversionGraph(),
            as_of=as_of,
            schedule_continues_beyond_events=True,
            post_horizon_daily_use_contributions=[
                (as_of + timedelta(days=20), Decimal("0.1")),
                (as_of + timedelta(days=30), Decimal("0.1")),
            ],
            scheduled_horizon_end=as_of + timedelta(days=10),
        )

        self.assertEqual(result.days_remaining, Decimal("40"))
        self.assertEqual(
            result.projected_runout_at,
            as_of + timedelta(days=40),
        )
