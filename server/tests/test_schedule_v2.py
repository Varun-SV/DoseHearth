from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from dosehearth.domain.scheduling import (
    CalendarLocalRule,
    CalendarRecurrence,
    CalendarRecurrenceKind,
    RelativeLocalRule,
    RoutineAnchor,
    TimezoneBehavior,
    generate_calendar_occurrences,
    generate_relative_occurrences,
)

REGIMEN_ID = UUID("ed81a7ec-bd13-4a71-a77d-3bc1b0063bde")
RULE_ID = UUID("f35d1ad8-a474-44c2-95d7-954643f84228")
ANCHOR_ID = UUID("3c828313-cdbd-4d9f-a45e-984b37816c70")


def test_every_two_calendar_days_stays_at_local_time_across_dst() -> None:
    rule = CalendarLocalRule(
        rule_id=RULE_ID,
        local_times=(time(8),),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 3, 6),
            interval=2,
        ),
        home_timezone="America/New_York",
        dose_variant="morning",
    )

    result = generate_calendar_occurrences(
        REGIMEN_ID,
        rule,
        datetime(2026, 3, 5, tzinfo=UTC),
        datetime(2026, 3, 13, tzinfo=UTC),
    )

    assert [item.nominal_local for item in result] == [
        datetime(2026, 3, 6, 8),
        datetime(2026, 3, 8, 8),
        datetime(2026, 3, 10, 8),
        datetime(2026, 3, 12, 8),
    ]
    # The DST transition makes one UTC gap 47 hours. An elapsed 48-hour rule
    # would instead drift to 09:00 local and is deliberately a different type.
    assert result[1].scheduled_at - result[0].scheduled_at == timedelta(hours=47)


def test_weekdays_specific_dates_cycles_and_exceptions_are_calendar_rules() -> None:
    weekly = CalendarLocalRule(
        rule_id=RULE_ID,
        local_times=(time(9),),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.WEEKLY,
            anchor_date=date(2026, 8, 17),
            weekdays=frozenset({0, 2, 4}),
        ),
        home_timezone="Asia/Kolkata",
        excluded_dates=frozenset({date(2026, 8, 21)}),
        included_dates=frozenset({date(2026, 8, 23)}),
    )
    result = generate_calendar_occurrences(
        REGIMEN_ID,
        weekly,
        datetime(2026, 8, 16, tzinfo=UTC),
        datetime(2026, 8, 25, tzinfo=UTC),
    )
    assert [item.nominal_local.date() for item in result] == [
        date(2026, 8, 17),
        date(2026, 8, 19),
        date(2026, 8, 23),
        date(2026, 8, 24),
    ]

    dates = CalendarRecurrence(
        kind=CalendarRecurrenceKind.SPECIFIC_DATES,
        specific_dates=frozenset({date(2026, 8, 24), date(2026, 8, 27)}),
    )
    assert dates.includes(date(2026, 8, 24))
    assert not dates.includes(date(2026, 8, 25))

    cycle = CalendarRecurrence(
        kind=CalendarRecurrenceKind.CYCLE,
        anchor_date=date(2026, 8, 1),
        on_days=3,
        off_days=2,
    )
    assert [cycle.includes(date(2026, 8, day)) for day in range(1, 7)] == [
        True,
        True,
        True,
        False,
        False,
        True,
    ]


def test_occurrence_identity_ignores_resolved_timezone() -> None:
    recurrence = CalendarRecurrence(
        kind=CalendarRecurrenceKind.DAILY,
        anchor_date=date(2026, 8, 21),
    )
    rule = CalendarLocalRule(
        rule_id=RULE_ID,
        local_times=(time(8),),
        recurrence=recurrence,
        home_timezone="Asia/Kolkata",
        timezone_behavior=TimezoneBehavior.TRAVEL_LOCAL,
        dose_variant="default",
    )
    start = datetime(2026, 8, 21, tzinfo=UTC)
    end = datetime(2026, 8, 22, tzinfo=UTC)

    london = generate_calendar_occurrences(
        REGIMEN_ID, rule, start, end, travel_timezone="Europe/London"
    )[0]
    paris = generate_calendar_occurrences(
        REGIMEN_ID, rule, start, end, travel_timezone="Europe/Paris"
    )[0]

    assert london.occurrence_id == paris.occurrence_id
    assert london.scheduled_at != paris.scheduled_at
    assert london.nominal_slot == "2026-08-21T08:00:00"


def test_relative_rule_uses_planned_override_and_can_cancel_one_date() -> None:
    anchor = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Dinner",
        default_local_time=time(20),
        overrides=(
            (date(2026, 8, 22), time(21)),
            (date(2026, 8, 23), None),
        ),
    )
    rule = RelativeLocalRule(
        rule_id=RULE_ID,
        anchor_id=ANCHOR_ID,
        offset=timedelta(minutes=-30),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 8, 21),
        ),
        home_timezone="Asia/Kolkata",
        dose_variant="before-dinner",
    )

    result = generate_relative_occurrences(
        REGIMEN_ID,
        rule,
        anchor,
        datetime(2026, 8, 20, tzinfo=UTC),
        datetime(2026, 8, 25, tzinfo=UTC),
    )

    assert [item.nominal_local for item in result] == [
        datetime(2026, 8, 21, 19, 30),
        datetime(2026, 8, 22, 20, 30),
        datetime(2026, 8, 24, 19, 30),
    ]
    assert result[0].nominal_slot == f"{ANCHOR_ID}:2026-08-21"


def test_actual_routine_event_retimes_but_does_not_reidentify_occurrence() -> None:
    """A same-day actual event may still retime a rule's occurrence, but
    only while the rule's own (offset-adjusted) planned instant has not
    yet passed -- an early breakfast, caught before the planned 08:30
    reminder would otherwise have fired, legitimately moves the dose
    earlier alongside it."""

    rule = RelativeLocalRule(
        rule_id=RULE_ID,
        anchor_id=ANCHOR_ID,
        offset=timedelta(minutes=30),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 8, 21),
        ),
        home_timezone="Asia/Kolkata",
        dose_variant="after-breakfast",
    )
    planned = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Breakfast",
        default_local_time=time(8),
    )
    observed = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Breakfast",
        default_local_time=time(8),
        # 07:00 IST -- earlier than the 08:00 default, recorded before the
        # planned 08:30 dose reminder (default + offset) would have fired.
        actual_events=(datetime(2026, 8, 21, 1, 30, tzinfo=UTC),),
    )
    window_start = datetime(2026, 8, 21, tzinfo=UTC)
    window_end = datetime(2026, 8, 22, tzinfo=UTC)
    # 07:15 IST: after the actual breakfast (07:00) but still ahead of the
    # planned reminder (08:30), so the retiming is genuinely prospective.
    same_day_now = datetime(2026, 8, 21, 1, 45, tzinfo=UTC)

    planned_occurrence = generate_relative_occurrences(
        REGIMEN_ID, rule, planned, window_start, window_end, now=same_day_now
    )[0]
    observed_occurrence = generate_relative_occurrences(
        REGIMEN_ID, rule, observed, window_start, window_end, now=same_day_now
    )[0]

    assert planned_occurrence.nominal_local == datetime(2026, 8, 21, 8, 30)
    assert observed_occurrence.nominal_local == datetime(2026, 8, 21, 7, 30)
    assert planned_occurrence.occurrence_id == observed_occurrence.occurrence_id
    for later in (
        datetime(2026, 8, 21, 4, tzinfo=UTC),
        datetime(2026, 8, 22, 6, tzinfo=UTC),
    ):
        historical = generate_relative_occurrences(
            REGIMEN_ID, rule, observed, window_start, window_end, now=later
        )[0]
        assert historical == observed_occurrence

    # An observation that has not happened at the projection instant cannot
    # change metadata, even if it arrived first during an offline sync.
    before_event = generate_relative_occurrences(
        REGIMEN_ID, rule, observed, window_start, window_end,
        now=datetime(2026, 8, 21, 1, tzinfo=UTC),
    )[0]
    assert before_event == planned_occurrence

    # Logging an early breakfast only after the planned reminder fired must
    # not rewrite that reminder's historical timestamp.
    backfilled = RoutineAnchor(
        anchor_id=ANCHOR_ID, label="Breakfast", default_local_time=time(8),
        actual_events=observed.actual_events,
        actual_event_recorded_at=(datetime(2026, 8, 21, 4, tzinfo=UTC),),
    )
    assert generate_relative_occurrences(
        REGIMEN_ID, rule, backfilled, window_start, window_end,
        now=datetime(2026, 8, 22, 6, tzinfo=UTC),
    )[0] == planned_occurrence


def test_actual_routine_event_cannot_retime_a_day_that_has_already_passed() -> None:
    """A late or backfilled routine event must not retroactively move an
    occurrence whose day is already over: the household may already have
    seen or resolved it against the planned/override time, and only the
    identity (anchor_id + date), not the scheduled instant, is meant to
    stay stable once the day is behind `now`."""

    rule = RelativeLocalRule(
        rule_id=RULE_ID,
        anchor_id=ANCHOR_ID,
        offset=timedelta(minutes=30),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 8, 21),
        ),
        home_timezone="Asia/Kolkata",
        dose_variant="after-breakfast",
    )
    observed = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Breakfast",
        default_local_time=time(8),
        actual_events=(datetime(2026, 8, 21, 3, 30, tzinfo=UTC),),
    )
    window_start = datetime(2026, 8, 21, tzinfo=UTC)
    window_end = datetime(2026, 8, 22, tzinfo=UTC)
    next_day_now = datetime(2026, 8, 22, 6, tzinfo=UTC)

    occurrence = generate_relative_occurrences(
        REGIMEN_ID, rule, observed, window_start, window_end, now=next_day_now
    )[0]

    assert occurrence.nominal_local == datetime(2026, 8, 21, 8, 30)


def test_actual_routine_event_cannot_retime_an_already_due_same_day_occurrence() -> None:
    """A same-day actual event must not retime an occurrence whose own
    (offset-adjusted) instant has already passed, even though the calendar
    date itself has not: a dose planned for 07:30 (30 minutes before an
    08:00 breakfast anchor) is already due by the time breakfast is
    actually recorded at 10:00 that same day, and the household may
    already have acted on the 07:30 reminder. Only an anchor event that is
    itself still prospective relative to `now` may retime this rule's
    occurrence, regardless of what calendar day it falls on."""

    rule = RelativeLocalRule(
        rule_id=RULE_ID,
        anchor_id=ANCHOR_ID,
        offset=timedelta(minutes=-30),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 8, 21),
        ),
        home_timezone="Asia/Kolkata",
        dose_variant="before-breakfast",
    )
    observed = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Breakfast",
        default_local_time=time(8),
        # 10:00 IST -- recorded well after the rule's own 07:30 IST due time.
        actual_events=(datetime(2026, 8, 21, 4, 30, tzinfo=UTC),),
    )
    window_start = datetime(2026, 8, 21, tzinfo=UTC)
    window_end = datetime(2026, 8, 22, tzinfo=UTC)
    # 10:30 IST: same day as both the planned and actual times, and after
    # both -- the naive "is the day still open" guard alone would allow
    # retiming here.
    same_day_now = datetime(2026, 8, 21, 5, 0, tzinfo=UTC)

    occurrence = generate_relative_occurrences(
        REGIMEN_ID, rule, observed, window_start, window_end, now=same_day_now
    )[0]

    assert occurrence.nominal_local == datetime(2026, 8, 21, 7, 30)


def test_actual_routine_event_is_ignored_without_an_explicit_now() -> None:
    """Omitting `now` must not silently fall back to always honoring actual
    events -- a caller that forgets to pass its own "as of" instant gets the
    safe planned/override value instead of an unbounded retroactive one."""

    rule = RelativeLocalRule(
        rule_id=RULE_ID,
        anchor_id=ANCHOR_ID,
        offset=timedelta(minutes=30),
        recurrence=CalendarRecurrence(
            kind=CalendarRecurrenceKind.DAILY,
            anchor_date=date(2026, 8, 21),
        ),
        home_timezone="Asia/Kolkata",
        dose_variant="after-breakfast",
    )
    observed = RoutineAnchor(
        anchor_id=ANCHOR_ID,
        label="Breakfast",
        default_local_time=time(8),
        actual_events=(datetime(2026, 8, 21, 3, 30, tzinfo=UTC),),
    )
    window_start = datetime(2026, 8, 21, tzinfo=UTC)
    window_end = datetime(2026, 8, 22, tzinfo=UTC)

    occurrence = generate_relative_occurrences(
        REGIMEN_ID, rule, observed, window_start, window_end
    )[0]

    assert occurrence.nominal_local == datetime(2026, 8, 21, 8, 30)
