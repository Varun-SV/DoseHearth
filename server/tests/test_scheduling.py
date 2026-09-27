from datetime import UTC, datetime, time, timedelta
from unittest import TestCase
from uuid import UUID

from dosehearth.domain.scheduling import (
    AmbiguousTimePolicy,
    FixedLocalRule,
    IntervalRule,
    PrnPolicy,
    TimezoneBehavior,
    evaluate_prn_policy,
    generate_fixed_occurrences,
    generate_interval_occurrences,
)

REGIMEN_ID = UUID("ed81a7ec-bd13-4a71-a77d-3bc1b0063bde")
RULE_ID = UUID("f35d1ad8-a474-44c2-95d7-954643f84228")


class FixedScheduleTests(TestCase):
    def test_generates_repeatable_occurrence_ids(self) -> None:
        rule = FixedLocalRule(
            rule_id=RULE_ID,
            local_times=(time(8), time(20)),
            home_timezone="Asia/Kolkata",
        )
        start = datetime(2026, 8, 1, tzinfo=UTC)
        end = datetime(2026, 8, 3, tzinfo=UTC)

        first = generate_fixed_occurrences(REGIMEN_ID, rule, start, end)
        second = generate_fixed_occurrences(REGIMEN_ID, rule, start, end)

        self.assertEqual(first, second)
        self.assertEqual(len(first), 4)
        self.assertEqual(first[0].scheduled_at, datetime(2026, 8, 1, 2, 30, tzinfo=UTC))

    def test_nonexistent_dst_time_moves_to_first_valid_minute(self) -> None:
        rule = FixedLocalRule(
            rule_id=RULE_ID,
            local_times=(time(2, 30),),
            home_timezone="America/New_York",
        )
        occurrences = generate_fixed_occurrences(
            REGIMEN_ID,
            rule,
            datetime(2026, 3, 8, tzinfo=UTC),
            datetime(2026, 3, 9, tzinfo=UTC),
        )

        self.assertEqual(len(occurrences), 1)
        self.assertEqual(occurrences[0].scheduled_at, datetime(2026, 3, 8, 7, tzinfo=UTC))

    def test_ambiguous_dst_time_can_choose_later_fold(self) -> None:
        rule = FixedLocalRule(
            rule_id=RULE_ID,
            local_times=(time(1, 30),),
            home_timezone="America/New_York",
            ambiguous_time_policy=AmbiguousTimePolicy.LATER,
        )
        occurrences = generate_fixed_occurrences(
            REGIMEN_ID,
            rule,
            datetime(2026, 11, 1, tzinfo=UTC),
            datetime(2026, 11, 2, tzinfo=UTC),
        )

        self.assertEqual(occurrences[0].scheduled_at, datetime(2026, 11, 1, 6, 30, tzinfo=UTC))

    def test_travel_local_requires_and_uses_travel_timezone(self) -> None:
        rule = FixedLocalRule(
            rule_id=RULE_ID,
            local_times=(time(8),),
            home_timezone="Asia/Kolkata",
            timezone_behavior=TimezoneBehavior.TRAVEL_LOCAL,
        )
        start = datetime(2026, 8, 1, tzinfo=UTC)
        end = datetime(2026, 8, 2, tzinfo=UTC)

        with self.assertRaisesRegex(ValueError, "travel_timezone"):
            generate_fixed_occurrences(REGIMEN_ID, rule, start, end)

        result = generate_fixed_occurrences(
            REGIMEN_ID,
            rule,
            start,
            end,
            travel_timezone="Europe/London",
        )
        self.assertEqual(result[0].scheduled_at, datetime(2026, 8, 1, 7, tzinfo=UTC))


class IntervalScheduleTests(TestCase):
    def test_interval_is_absolute_across_timezone_changes(self) -> None:
        rule = IntervalRule(
            rule_id=RULE_ID,
            anchor_utc=datetime(2026, 8, 1, 1, tzinfo=UTC),
            every=timedelta(hours=6),
        )
        result = generate_interval_occurrences(
            REGIMEN_ID,
            rule,
            datetime(2026, 8, 1, 5, tzinfo=UTC),
            datetime(2026, 8, 1, 20, tzinfo=UTC),
        )
        self.assertEqual(
            [item.scheduled_at.hour for item in result],
            [7, 13, 19],
        )


class PrnPolicyTests(TestCase):
    def test_blocks_when_rolling_limit_is_reached(self) -> None:
        policy = PrnPolicy(max_doses=2, rolling_window=timedelta(hours=24))
        requested = datetime(2026, 8, 2, 12, tzinfo=UTC)
        decision = evaluate_prn_policy(
            policy,
            [
                datetime(2026, 8, 1, 13, tzinfo=UTC),
                datetime(2026, 8, 2, 8, tzinfo=UTC),
            ],
            requested,
        )
        self.assertFalse(decision.permitted)
        self.assertEqual(decision.reason, "rolling_limit")
        self.assertEqual(decision.next_permitted_at, datetime(2026, 8, 2, 13, tzinfo=UTC))

    def test_a_backdated_dose_is_checked_against_later_confirmed_doses_too(self) -> None:
        """Two existing doses already 2h and 6h apart pass the rolling
        limit on their own (any 24h window sees at most 2). Backfilling a
        third, earlier dose must still be checked against the window that
        the LATER doses fall into, not just what came before the backfill:
        filtering to predecessors alone would see zero prior doses and
        wrongly permit it, letting three doses land in one 24h window."""

        policy = PrnPolicy(max_doses=2, rolling_window=timedelta(hours=24))
        later_doses = [
            datetime(2026, 8, 2, 10, tzinfo=UTC),
            datetime(2026, 8, 2, 14, tzinfo=UTC),
        ]
        backdated_request = datetime(2026, 8, 2, 8, tzinfo=UTC)

        decision = evaluate_prn_policy(policy, later_doses, backdated_request)

        self.assertFalse(decision.permitted)
        self.assertEqual(decision.reason, "rolling_limit")

    def test_a_backdated_dose_is_checked_against_a_later_doses_minimum_interval(self) -> None:
        policy = PrnPolicy(
            max_doses=10,
            rolling_window=timedelta(hours=24),
            minimum_interval=timedelta(hours=4),
        )
        later_dose = [datetime(2026, 8, 2, 10, tzinfo=UTC)]
        backdated_request = datetime(2026, 8, 2, 9, tzinfo=UTC)

        decision = evaluate_prn_policy(policy, later_dose, backdated_request)

        self.assertFalse(decision.permitted)
        self.assertEqual(decision.reason, "minimum_interval")

    def test_minimum_interval_can_be_stricter(self) -> None:
        policy = PrnPolicy(
            max_doses=4,
            rolling_window=timedelta(hours=24),
            minimum_interval=timedelta(hours=6),
        )
        decision = evaluate_prn_policy(
            policy,
            [datetime(2026, 8, 2, 8, tzinfo=UTC)],
            datetime(2026, 8, 2, 12, tzinfo=UTC),
        )
        self.assertFalse(decision.permitted)
        self.assertEqual(decision.next_permitted_at, datetime(2026, 8, 2, 14, tzinfo=UTC))
