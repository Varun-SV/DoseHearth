from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth.domain.inventory import ConversionGraph, StockLot, forecast_runout


def test_profile_creation_rejects_unknown_timezone(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    response = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Bad timezone",
            "profile_type": "adult",
            "timezone": "Not/A_Real_Timezone",
        },
    )

    assert response.status_code == 422, response.text
    assert "unknown IANA timezone" in response.json()["detail"]


def test_prn_preflight_can_select_one_of_multiple_rules(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    variant_id = str(uuid4())
    first_rule_id = str(uuid4())
    second_rule_id = str(uuid4())
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "PRN dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "prn",
                        "rule_id": first_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 2,
                        "rolling_window_hours": "24",
                        "minimum_interval_hours": "4",
                    },
                    {
                        "kind": "prn",
                        "rule_id": second_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 1,
                        "rolling_window_hours": "8",
                        "minimum_interval_hours": "6",
                    },
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "start_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    regimen_id = response.json()["id"]

    ambiguous = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
    )
    assert ambiguous.status_code == 422, ambiguous.text
    assert "rule_id is required" in ambiguous.json()["detail"]

    selected = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
        params={"rule_id": first_rule_id},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["permitted"] is True


def test_relative_preview_missing_anchor_returns_client_error(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    variant_id = str(uuid4())
    response = client.post(
        "/api/v1/schedule/preview",
        headers=household["headers"],
        json={
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Breakfast dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "relative",
                        "rule_id": str(uuid4()),
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": str(uuid4()),
                        "offset_minutes": -30,
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": now.date().isoformat(),
                            "interval": 1,
                        },
                    }
                ],
            },
            "profile_id": household["profile"]["id"],
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "window_start": now.isoformat(),
            "window_end": (now + timedelta(days=2)).isoformat(),
        },
    )

    assert response.status_code == 422, response.text
    assert "missing routine anchor" in response.json()["detail"]


def test_relative_preview_reflects_the_same_actual_event_the_live_schedule_would(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The preview must not be permanently blind to a same-day actual
    routine event: once saved, the live /schedule read retimes today's
    occurrence against it, so a preview that never does would show the
    manager a schedule that changes the instant they save it."""

    # occurred_at can no longer be a future timestamp (schemas.py rejects
    # it), and an actual event only retimes a day that has not concluded
    # relative to real "now", so the only day this can exercise is today
    # in the rule's own timezone -- computed off the real clock, with a
    # window generously padded around "now" so a UTC/Kolkata date-boundary
    # mismatch can't drop the occurrence out of range. Retiming is also
    # gated on the rule's own offset-adjusted planned instant not having
    # passed yet (see RelativeLocalRule.time_on), so the anchor's default
    # is pinned to right now rather than a fixed clock time: with the
    # rule's own +30min offset that keeps the planned instant a comfortable
    # 30 minutes ahead of "now" no matter what time of day the suite runs.
    kolkata = ZoneInfo("Asia/Kolkata")
    now = datetime.now(UTC)
    target_date = now.astimezone(kolkata).date()
    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Breakfast",
            "default_local_time": now.astimezone(kolkata).strftime("%H:%M:%S"),
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    actual_utc = now - timedelta(minutes=1)
    expected_local = (actual_utc.astimezone(kolkata) + timedelta(minutes=30)).replace(
        tzinfo=None
    )
    event = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "routine_anchor_id": anchor_id,
            "occurred_at": actual_utc.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert event.status_code == 201, event.text

    variant_id = str(uuid4())
    window_start = now - timedelta(days=2)
    window_end = now + timedelta(days=2)
    response = client.post(
        "/api/v1/schedule/preview",
        headers=household["headers"],
        json={
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "After breakfast",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "relative",
                        "rule_id": str(uuid4()),
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": anchor_id,
                        "offset_minutes": 30,
                        "recurrence": {
                            "kind": "specific_dates",
                            "specific_dates": [target_date.isoformat()],
                        },
                    }
                ],
            },
            "profile_id": household["profile"]["id"],
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    occurrences = response.json()
    assert len(occurrences) == 1
    assert occurrences[0]["nominal_local"] == expected_local.isoformat()


def test_routine_event_rejects_a_materially_future_occurred_at(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A future observation is not late data entry, it is impossible: the
    routine has not happened yet. Without this check, live relative
    projection would treat it as the actual anchor time and move the
    corresponding medication occurrence and reminder."""

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Breakfast",
            "default_local_time": "08:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text

    future = datetime.now(UTC) + timedelta(hours=1)
    response = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "routine_anchor_id": anchor.json()["id"],
            "occurred_at": future.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert response.status_code == 422, response.text

    within_tolerance = datetime.now(UTC) + timedelta(minutes=1)
    accepted = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "routine_anchor_id": anchor.json()["id"],
            "occurred_at": within_tolerance.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert accepted.status_code == 201, accepted.text


def _elapsed_plus_prn_schedule() -> dict[str, Any]:
    scheduled_variant = str(uuid4())
    prn_variant = str(uuid4())
    return {
        "version": 2,
        "dose_variants": [
            {
                "variant_id": scheduled_variant,
                "label": "Scheduled dose",
                "prescribed_quantity": "1",
                "prescribed_unit": "tablet",
                "inventory_quantity": "1",
                "inventory_unit": "tablet",
            },
            {
                "variant_id": prn_variant,
                "label": "As-needed dose",
                "prescribed_quantity": "1",
                "prescribed_unit": "tablet",
                "inventory_quantity": "1",
                "inventory_unit": "tablet",
            },
        ],
        "rules": [
            {
                "kind": "elapsed_interval",
                "dose_variant_id": scheduled_variant,
                "anchor_utc": datetime.now(UTC).isoformat(),
                "every_minutes": "480",
            },
            {
                "kind": "prn",
                "dose_variant_id": prn_variant,
                "max_doses": 4,
                "rolling_window_hours": "24",
            },
        ],
    }


def test_regimen_create_allows_prn_alongside_elapsed_interval(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A PRN rule has no timezone behavior and generates no timed
    occurrences, so it must not be rejected as elapsed-incompatible --
    mixed scheduled/PRN plans are otherwise supported, and the forecast
    service already reports this exact combination as
    scheduled_only_prn_excluded."""

    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": _elapsed_plus_prn_schedule(),
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": datetime.now(UTC).isoformat(),
        },
    )
    assert response.status_code == 201, response.text


def test_schedule_preview_allows_prn_alongside_elapsed_interval(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    response = client.post(
        "/api/v1/schedule/preview",
        headers=household["headers"],
        json={
            "schedule": _elapsed_plus_prn_schedule(),
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "window_start": now.isoformat(),
            "window_end": (now + timedelta(days=2)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text


def test_expiring_today_stock_is_capped_at_local_midnight() -> None:
    as_of = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
    lot = StockLot(
        lot_id=uuid4(),
        quantity=Decimal("10"),
        unit="tablet",
        expires_on=as_of.date(),
    )

    result = forecast_runout(
        [lot],
        Decimal("1"),
        "tablet",
        ConversionGraph(),
        as_of=as_of,
    )

    assert result.days_remaining == Decimal("0.5")
    assert result.projected_runout_at == datetime(2026, 8, 25, 0, 0, tzinfo=UTC)


def test_nonuniform_schedule_events_pin_the_exact_runout_moment() -> None:
    """A taper or front-loaded schedule doses unevenly; flattening it into a
    single average and applying that evenly across the whole forecast would
    put the runout date wildly off. Passing the real per-dose events must
    make the forecast run out exactly when the schedule -- not the average
    -- actually exhausts the stock.
    """

    as_of = datetime(2026, 1, 1, tzinfo=UTC)
    lot = StockLot(lot_id=uuid4(), quantity=Decimal("10"), unit="tablet")

    # Heavy dosing on day 0, then a single light dose per day after: the
    # 10 tablets are gone partway through the third scheduled dose of day 1.
    events = [
        (as_of + timedelta(hours=8), Decimal("4")),
        (as_of + timedelta(hours=20), Decimal("4")),
        (as_of + timedelta(days=1, hours=8), Decimal("1")),
        (as_of + timedelta(days=1, hours=20), Decimal("1")),
        (as_of + timedelta(days=2, hours=8), Decimal("1")),
    ]
    # A flat average over a much longer horizon would suggest the stock
    # lasts far longer than it actually does.
    flat_average = Decimal("11") / Decimal(90)

    result = forecast_runout(
        [lot],
        flat_average,
        "tablet",
        ConversionGraph(),
        as_of=as_of,
        scheduled_consumption=events,
    )

    assert result.projected_runout_at == as_of + timedelta(days=2, hours=8)
    assert result.days_remaining == Decimal(56) / Decimal(24)


def test_nonuniform_schedule_events_check_expiry_against_local_not_utc_date() -> None:
    """A dose event's occurred_at is a UTC instant. Testing lot expiry
    against its raw UTC date instead of the forecast's own local date can
    pick the wrong calendar day for a household east of UTC: a dose just
    after local midnight has a UTC date that is still the previous day,
    which would wrongly treat a lot that already expired locally as usable.
    """

    zone = timezone(timedelta(hours=10))
    as_of = datetime(2026, 1, 1, 0, 0, tzinfo=zone)
    lot = StockLot(
        lot_id=uuid4(), quantity=Decimal("10"), unit="tablet", expires_on=date(2026, 1, 1)
    )
    # 14:30 UTC on Jan 1 is 00:30 on Jan 2 in UTC+10 -- local Jan 2, even
    # though the raw UTC date is still Jan 1. A day later, both the UTC and
    # local dates already agree the lot is well past its Jan-1 expiry, so
    # this second event fails regardless of which date the first one used.
    first = datetime(2026, 1, 1, 14, 30, tzinfo=UTC)
    second = datetime(2026, 1, 2, 14, 30, tzinfo=UTC)

    result = forecast_runout(
        [lot],
        Decimal("1"),
        "tablet",
        ConversionGraph(),
        as_of=as_of,
        scheduled_consumption=[(first, Decimal("1")), (second, Decimal("1"))],
    )

    # The lot expired locally on Jan 1 and the first dose falls on local
    # Jan 2, so the lot must never be usable for either dose -- the
    # forecast runs out at the first event, not the second.
    assert result.projected_runout_at == first


def test_extrapolation_stops_once_a_finite_schedule_has_ended() -> None:
    """If the events passed in are the schedule's complete future -- not
    merely truncated by the projection horizon -- running out of events
    without exhausting stock must not invent a later runout date for
    doses that are never actually going to happen.
    """

    as_of = datetime(2026, 1, 1, tzinfo=UTC)
    lot = StockLot(lot_id=uuid4(), quantity=Decimal("3"), unit="tablet")
    events = [
        (as_of + timedelta(days=1), Decimal("1")),
        (as_of + timedelta(days=2), Decimal("1")),
    ]

    result = forecast_runout(
        [lot],
        Decimal("1"),
        "tablet",
        ConversionGraph(),
        as_of=as_of,
        scheduled_consumption=events,
        schedule_continues_beyond_events=False,
    )

    assert result.days_remaining is None
    assert result.projected_runout_at is None


def test_scheduled_events_exhausted_extends_at_the_flat_rate() -> None:
    """Once the known schedule of events runs out without exhausting stock,
    the forecast must keep going at the flat rate from where it left off,
    not treat the medication as never running out.
    """

    as_of = datetime(2026, 1, 1, tzinfo=UTC)
    lot = StockLot(lot_id=uuid4(), quantity=Decimal("10"), unit="tablet")
    events = [(as_of + timedelta(hours=8), Decimal("2"))]
    rate = Decimal("1")

    result = forecast_runout(
        [lot],
        rate,
        "tablet",
        ConversionGraph(),
        as_of=as_of,
        scheduled_consumption=events,
    )

    # 2 tablets consumed by the one known event, 8 left at 1/day from there.
    assert result.days_remaining == Decimal(8) + Decimal(8) / Decimal(24)
    assert result.projected_runout_at == as_of + timedelta(hours=8) + timedelta(days=8)


def test_a_front_loaded_regimen_forecasts_a_much_sooner_runout_than_the_average(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Two concurrent regimens for the same medication -- one a short, heavy
    burst ending soon, the other a low, indefinite maintenance dose -- must
    have the burst's near-term consumption reflected in the forecast, not
    smeared away into something close to the indefinite maintenance dose's
    own steady rate.
    """

    now = datetime.now(UTC)
    burst = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "fixed",
                "local_times": ["00:05", "04:05", "08:05", "12:05", "16:05", "20:05"],
            },
            "dose_quantity": "5",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(hours=1)).isoformat(),
            "end_at": (now + timedelta(days=1)).isoformat(),
        },
    )
    assert burst.status_code == 201, burst.text

    maintenance = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["09:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(hours=1)).isoformat(),
            "acknowledge_concurrent": True,
        },
    )
    assert maintenance.status_code == 201, maintenance.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    body = forecast.json()
    usable_quantity = Decimal(body["usable_quantity"])
    daily_average = Decimal(body["projected_daily_use"])
    days_remaining = Decimal(body["days_remaining"])
    assert daily_average > 0

    # What a household blind to the burst -- going only by the indefinite
    # maintenance dose's own steady 1/day rate -- would have expected.
    maintenance_only_days_remaining = usable_quantity / Decimal("1")
    assert days_remaining < maintenance_only_days_remaining / 2

    added = client.post(
        "/api/v1/inventory/lots", headers=household["headers"],
        json={"medication_id": household["medication"]["id"],
              "quantity": "500", "canonical_unit": "tablet"},
    )
    assert added.status_code == 201, added.text
    after_horizon = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    # Once the brief high-dose course ends, only the daily maintenance
    # rule may consume the several hundred tablets left past the horizon.
    assert Decimal(after_horizon.json()["days_remaining"]) > Decimal("450")


def test_prn_dose_history_is_scoped_to_its_own_rule(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A dose logged under one PRN rule must not count against a different
    PRN rule's rolling/minimum-interval limit in the same regimen."""

    variant_id = str(uuid4())
    tight_rule_id = str(uuid4())
    loose_rule_id = str(uuid4())
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "PRN dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "prn",
                        "rule_id": tight_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 1,
                        "rolling_window_hours": "24",
                    },
                    {
                        "kind": "prn",
                        "rule_id": loose_rule_id,
                        "dose_variant_id": variant_id,
                        "max_doses": 5,
                        "rolling_window_hours": "24",
                    },
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "start_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    regimen_id = response.json()["id"]

    logged = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen_id,
            "occurrence_id": str(uuid4()),
            "rule_id": tight_rule_id,
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
            "expected_revision": 0,
        },
    )
    assert logged.status_code == 201, logged.text

    still_permitted = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
        params={"rule_id": loose_rule_id},
    )
    assert still_permitted.status_code == 200, still_permitted.text
    assert still_permitted.json()["permitted"] is True

    now_exhausted = client.get(
        f"/api/v1/doses/prn-check/{regimen_id}",
        headers=household["headers"],
        params={"rule_id": tight_rule_id},
    )
    assert now_exhausted.status_code == 200, now_exhausted.text
    assert now_exhausted.json()["permitted"] is False


def test_routine_anchor_rejects_a_whitespace_only_label(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    response = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "   ",
            "default_local_time": "08:00",
        },
    )
    assert response.status_code == 422, response.text


def test_migrated_fixed_regimen_reports_v1_compatible_schedule_rule(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The response's legacy `schedule_rule` field must still read `kind:
    "fixed"` for a plain daily local-time regimen, or the mobile app's
    travel-local detection (which keys off that value) silently breaks."""

    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["schedule_rule"]["kind"] == "fixed"
    assert sorted(response.json()["schedule_rule"]["local_times"]) == ["08:00", "20:00"]


def test_manager_can_end_an_open_travel_context(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    created = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["effective_until"] is None

    ended = client.post(
        f"/api/v1/travel-contexts/{created.json()['id']}/end",
        headers=household["headers"],
        json={"effective_until": now.isoformat()},
    )
    assert ended.status_code == 200, ended.text
    assert ended.json()["effective_until"] is not None


def test_omit_mode_keeps_verified_travel_context_segments(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    now = datetime.now(UTC)
    context_payload = {
        "profile_id": household["profile"]["id"],
        "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=1)).isoformat(),
        "effective_until": (now + timedelta(days=2)).isoformat(),
        "note": "Verified travel",
    }
    preview = client.post(
        "/api/v1/travel-contexts/preview",
        headers=household["headers"],
        json=context_payload,
    )
    assert preview.status_code == 200, preview.text
    created = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json=context_payload,
    )
    assert created.status_code == 201, created.text

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={
            "profile_id": household["profile"]["id"],
            "omit_unresolved_travel_local": "true",
        },
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    assert regimen.json()["id"] in {item["regimen_id"] for item in scheduled}
    assert {item["timezone"] for item in scheduled} == {"Europe/London"}


def test_repeated_override_upserts_for_the_same_date_update_in_place(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """upsert_override does a plain check-then-write: without serializing it,
    two requests for the same anchor and date that both see no existing row
    would both try to INSERT and one would fail on the unique constraint.
    Two sequential upserts for the same date must always converge on a
    single, updated row rather than a duplicate or an unhandled error.
    """

    # A day already concluded is now rejected (see the retroactive-override
    # test below), so this uses a date safely ahead of "today" in the
    # profile's own timezone rather than a hardcoded one.
    target_date = (datetime.now(UTC) + timedelta(hours=5, minutes=30, days=1)).date().isoformat()

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    first = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": target_date, "local_time": "21:00:00"},
    )
    assert first.status_code == 200, first.text

    second = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": target_date, "local_time": "22:00:00", "note": "Pushed later"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["local_time"] == "22:00:00"

    overrides = client.get(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
    )
    assert overrides.status_code == 200, overrides.text
    matching = [item for item in overrides.json() if item["local_date"] == target_date]
    assert len(matching) == 1
    assert matching[0]["local_time"] == "22:00:00"
    assert matching[0]["note"] == "Pushed later"


def test_upsert_override_rejects_a_date_that_has_already_concluded(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A relative rule's occurrence identity stays anchored to
    anchor_id + date while time_on() recomputes scheduled_at from the
    override on every read. Backdating one for an already-concluded day
    would retroactively move (or, with local_time=None, erase) an
    occurrence from schedule projection even if a dose was already
    resolved against its stable ID -- unlike an override planned ahead
    that simply falls into the past naturally, this must be rejected."""

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    kolkata = ZoneInfo("Asia/Kolkata")
    concluded_date = (datetime.now(UTC).astimezone(kolkata).date() - timedelta(days=1)).isoformat()

    response = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": concluded_date, "local_time": "21:00:00"},
    )
    assert response.status_code == 422, response.text
    assert "concluded" in response.json()["detail"]


def test_archiving_an_unused_routine_anchor_removes_it_from_the_default_list(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The web admin now offers archival for stale anchors (previously only
    reachable via the API); confirm the endpoint it calls behaves as that
    UI expects -- success, then gone from the default (non-archived) list.
    """

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Unused anchor",
            "default_local_time": "08:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    archived = client.delete(
        f"/api/v1/routines/anchors/{anchor_id}", headers=household["headers"]
    )
    assert archived.status_code == 204, archived.text

    listed = client.get("/api/v1/routines/anchors", headers=household["headers"])
    assert listed.status_code == 200, listed.text
    assert anchor_id not in {item["id"] for item in listed.json()}


def test_creating_an_anchor_for_an_archived_profile_is_rejected(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """create_anchor must consult the profile's archival state through the
    same locked read create_regimen and travel-context creation use, not a
    plain unlocked check-then-write, or it can race archive_profile and
    leave a new active anchor attached to an archived profile."""

    profile_id = household["profile"]["id"]
    archived = client.delete(
        f"/api/v1/profiles/{profile_id}",
        headers=household["headers"],
        params={"stop_active_regimens": True},
    )
    assert archived.status_code == 204, archived.text

    rejected = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": profile_id,
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert rejected.status_code == 409
    assert "archived profile" in rejected.json()["detail"]


def test_v1_compat_response_preserves_a_recurrence_interval_greater_than_one(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """_v1_compat_schedule_rule reduces a V2 calendar rule back to the V1
    fixed shape for legacy clients, but the V1 shape has no interval field.
    An every-2-days rule silently collapsing to plain daily would mislead
    every legacy consumer of schedule_rule, including the mobile app's
    travel-local compatibility check."""

    variant_id = str(uuid4())
    start = datetime.now(UTC)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Every other day",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": variant_id,
                        "local_times": ["08:00"],
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": start.date().isoformat(),
                            "interval": 2,
                        },
                    }
                ],
            },
            "home_timezone": "UTC",
            "start_at": start.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text
    schedule_rule = regimen.json()["schedule_rule"]
    assert schedule_rule["kind"] == "calendar"
    assert schedule_rule["recurrence"]["interval"] == 2


@pytest.mark.parametrize("ended", [False, True])
def test_archiving_a_routine_anchor_referenced_by_an_active_regimen_is_rejected(
    client: TestClient,
    household: dict[str, Any],
    ended: bool,
) -> None:
    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    variant_id = str(uuid4())
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "After dinner",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "relative",
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": anchor_id,
                        "offset_minutes": 30,
                        "recurrence": {"kind": "daily", "anchor_date": "2026-08-22"},
                    }
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "start_at": "2026-08-21T00:00:00Z",
            "end_at": (datetime.now(UTC) - timedelta(days=1)).isoformat() if ended else None,
        },
    )
    assert regimen.status_code == 201, regimen.text

    rejected = client.delete(
        f"/api/v1/routines/anchors/{anchor_id}", headers=household["headers"]
    )
    assert rejected.status_code == (204 if ended else 409), rejected.text
    if not ended:
        assert "used by active regimens" in rejected.json()["detail"]["message"]


def test_forecast_reports_no_runout_once_a_finite_regimen_has_ended(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A regimen that stops within the projection horizon has a genuinely
    finite future: once its last dose is accounted for, there is nothing
    left to consume the rest of the stock, ever. The forecast must not
    invent a later runout date for it by extrapolating the flat average
    past the point the schedule actually ends.
    """

    now = datetime.now(UTC)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["09:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(hours=1)).isoformat(),
            "end_at": (now + timedelta(days=3)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    body = forecast.json()
    # The household fixture stocks 30 tablets; the ended regimen consumes
    # at most a handful of them, leaving plenty nothing will ever touch.
    assert body["days_remaining"] is None
    assert body["projected_runout_at"] is None


def test_forecast_does_not_extrapolate_past_a_specific_date_that_lands_on_the_horizon(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A specific-dates schedule whose last date equals the 90-day horizon
    date, but whose local time on that date is already behind the horizon
    instant, has genuinely finished by the horizon -- the continuation check
    must compare instants, not just calendar dates, or it wrongly keeps
    extrapolating a flat daily average past a schedule that has ended."""

    now = datetime.now(UTC)
    horizon_date = (now + timedelta(days=90)).date()
    variant_id = str(uuid4())
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Standard dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": variant_id,
                        # Midnight UTC on the horizon date is before "now"'s
                        # time of day 90 days later for any test run that
                        # isn't started at exactly midnight UTC.
                        "local_times": ["00:00"],
                        "recurrence": {
                            "kind": "specific_dates",
                            "specific_dates": [horizon_date.isoformat()],
                        },
                    }
                ],
            },
            "home_timezone": "UTC",
            "start_at": now.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    body = forecast.json()
    # The household fixture stocks 30 tablets; the single dose 90 days out
    # consumes 1 of them, leaving plenty nothing will ever touch once the
    # schedule is correctly recognized as finished.
    assert body["days_remaining"] is None
    assert body["projected_runout_at"] is None


def test_forecast_accounts_for_a_finite_specific_date_beyond_the_normal_horizon(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A second explicit date after day 90 is still a real finite event, not
    evidence that the schedule repeats forever. Include that event exactly
    and stop; do not turn the one in-horizon dose into an indefinite rate."""

    now = datetime.now(UTC)
    variant_id = str(uuid4())
    specific_dates = [
        (now + timedelta(days=1)).date().isoformat(),
        (now + timedelta(days=120)).date().isoformat(),
    ]
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Finite dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": variant_id,
                        "local_times": ["23:59"],
                        "recurrence": {
                            "kind": "specific_dates",
                            "specific_dates": specific_dates,
                        },
                    }
                ],
            },
            "home_timezone": "UTC",
            "start_at": now.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )

    assert forecast.status_code == 200, forecast.text
    body = forecast.json()
    assert body["forecastability"] == "deterministic_schedule"
    assert body["days_remaining"] is None
    assert body["projected_runout_at"] is None


def test_forecast_extrapolates_a_regimen_recurring_beyond_a_short_probe(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A calendar recurrence every 120 days has only one dose inside the
    90-day forecast horizon, and its next dose lands well past a
    fixed-width continuation probe of just a few days. That must not be
    mistaken for a schedule that has actually finished: the household still
    has stock earmarked for that far-future dose, so the forecast must keep
    projecting a runout instead of reporting none.
    """

    now = datetime.now(UTC)
    start = now - timedelta(hours=1)
    variant_id = str(uuid4())
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "Standard dose",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": variant_id,
                        "local_times": ["08:00"],
                        "recurrence": {
                            # Anchored 10 days out (unambiguously still
                            # ahead of "now", regardless of what time of
                            # day the test happens to run) so exactly one
                            # occurrence -- not zero, not two -- falls
                            # inside the 90-day horizon; the next is 120
                            # days after that, past both the horizon and
                            # any short continuation probe.
                            "kind": "daily",
                            "anchor_date": (start + timedelta(days=10)).date().isoformat(),
                            "interval": 120,
                        },
                    }
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "start_at": start.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    body = forecast.json()
    # The single dose inside the 90-day horizon uses only 1 of the
    # household fixture's 30 tablets. The regimen recurs forever (no
    # active_until), so the remaining stock must still project a runout
    # rather than being reported as never running out.
    assert body["days_remaining"] is not None
    assert body["projected_runout_at"] is not None


def _fixed_regimen_payload(household: dict[str, Any], start: datetime) -> dict[str, Any]:
    return {
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "home_timezone": "Asia/Kolkata",
        "start_at": start.isoformat(),
    }


def test_regimen_create_rejects_an_allowed_actions_policy_without_taken(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A policy that can never confirm the dose was taken makes the regimen
    impossible to resolve normally, so it is rejected at creation rather than
    silently accepted and only discovered the first time a caregiver tries to
    log the dose."""

    start = datetime.now(UTC) - timedelta(days=1)
    payload = _fixed_regimen_payload(household, start)
    payload["allowed_actions"] = ["skipped", "missed"]

    response = client.post("/api/v1/regimens", headers=household["headers"], json=payload)

    assert response.status_code == 422, response.text
    assert "allowed_actions must include 'taken'" in response.text


def test_regimen_create_echoes_a_restricted_allowed_actions_policy(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    start = datetime.now(UTC) - timedelta(days=1)
    payload = _fixed_regimen_payload(household, start)
    payload["allowed_actions"] = ["taken", "skipped"]

    response = client.post("/api/v1/regimens", headers=household["headers"], json=payload)

    assert response.status_code == 201, response.text
    assert response.json()["allowed_actions"] == ["taken", "skipped"]


def test_regimen_create_without_allowed_actions_permits_every_action(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    start = datetime.now(UTC) - timedelta(days=1)
    payload = _fixed_regimen_payload(household, start)

    response = client.post("/api/v1/regimens", headers=household["headers"], json=payload)

    assert response.status_code == 201, response.text
    assert response.json()["allowed_actions"] is None


def test_dose_log_rejects_an_action_outside_the_regimens_allowed_actions(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    start = datetime.now(UTC) - timedelta(days=1)
    payload = _fixed_regimen_payload(household, start)
    payload["allowed_actions"] = ["taken", "skipped"]
    regimen = client.post("/api/v1/regimens", headers=household["headers"], json=payload)
    assert regimen.status_code == 201, regimen.text

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    target = next(item for item in schedule if item["regimen_id"] == regimen.json()["id"])

    rejected = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "occurrence_kind": "scheduled",
            "rule_id": target["rule_id"],
            "dose_variant_id": target["dose_variant_id"],
            "scheduled_at": target["scheduled_at"],
            "expected_revision": 0,
            "action": "vomited",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert "is not permitted for this regimen" in rejected.text

    permitted = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "occurrence_kind": "scheduled",
            "rule_id": target["rule_id"],
            "dose_variant_id": target["dose_variant_id"],
            "scheduled_at": target["scheduled_at"],
            "expected_revision": 0,
            "action": "skipped",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert permitted.status_code == 201, permitted.text


def _store_household_timezone(value: str) -> None:
    """Write a household timezone the API would never accept.

    /setup validates the zone, so the only way to reach the state a legacy
    installation is in -- configured before that validation existed -- is to
    put the value there directly.
    """

    from sqlalchemy import select

    from dosehearth import db
    from dosehearth.models import Household

    with db.session_scope() as session:
        household = session.scalars(select(Household)).one()
        household.default_timezone = value


def test_an_unresolvable_legacy_household_timezone_is_actionable_not_a_500(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Forecasting must not crash on a timezone this build cannot resolve.

    An installation set up before /setup validated the zone can be carrying
    one that no longer resolves. `ZoneInfo(...)` on it raised straight out of
    forecast_medication, past its error handling, as a 500 with nothing a
    manager could act on -- and there was no route to repair the value.
    """

    _store_household_timezone("Mars/Olympus_Mons")

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 409, forecast.text
    detail = forecast.json()["detail"]
    # Actionable: it names the offending value and what must happen next.
    assert "Mars/Olympus_Mons" in detail
    assert "manager" in detail

    # The stored value is preserved exactly as it was. Quietly reinterpreting
    # it as UTC would restate every recorded and projected dose time.
    current = client.get("/api/v1/household/timezone", headers=household["headers"])
    assert current.status_code == 200, current.text
    assert current.json() == {
        "default_timezone": "Mars/Olympus_Mons",
        "resolvable": False,
    }


def test_a_manager_can_repair_an_unresolvable_household_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """The repair path: an explicit manager decision, then forecasting works."""

    _store_household_timezone("Mars/Olympus_Mons")

    rejected = client.put(
        "/api/v1/household/timezone",
        headers=household["headers"],
        json={"default_timezone": "Also/Not_Real"},
    )
    assert rejected.status_code == 422, rejected.text

    # Still untouched after a rejected repair.
    assert (
        client.get("/api/v1/household/timezone", headers=household["headers"]).json()[
            "default_timezone"
        ]
        == "Mars/Olympus_Mons"
    )

    repaired = client.put(
        "/api/v1/household/timezone",
        headers=household["headers"],
        json={"default_timezone": "Asia/Kolkata"},
    )
    assert repaired.status_code == 200, repaired.text
    assert repaired.json() == {"default_timezone": "Asia/Kolkata", "resolvable": True}

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text


def test_lot_expiry_on_consumption_follows_the_household_inventory_timezone(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """Expiry is a household inventory decision, not a per-person one.

    The forecast decides what is still usable in the household timezone. If a
    consumed dose decides it in the profile's zone instead, the same lot reads
    as usable in one view and expired in the other for a dose taken near local
    midnight -- and stock is silently drawn from an expired lot.

    Household is Asia/Kolkata (UTC+5:30); the profile is America/Los_Angeles
    (UTC-7). At 19:00Z on the expiry date it is already the next day in the
    household zone -- so the lot has expired -- while it is still mid-afternoon
    on the expiry date for the profile.
    """

    from dosehearth import db
    from dosehearth.models import DoseEvent, Household, Profile, StockLot

    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Traveller",
            "profile_type": "adult",
            "timezone": "America/Los_Angeles",
        },
    ).json()
    medication = client.post(
        "/api/v1/medications",
        headers=manager,
        json={
            "exact_wording": "Warfarin 5mg tablet",
            "canonical_unit": "tablet",
            "dose_form": "tablet",
            "unit_conversions": [],
        },
    ).json()
    lot = client.post(
        "/api/v1/inventory/lots",
        headers=manager,
        json={
            "medication_id": medication["id"],
            "quantity": "10",
            "canonical_unit": "tablet",
            "expires_on": "2026-03-10",
        },
    )
    assert lot.status_code == 201, lot.text

    with db.session_scope() as session:
        household = session.scalars(select(Household)).one()
        assert household.default_timezone == "Asia/Kolkata"
        assert session.get(Profile, UUID(profile["id"])).timezone == "America/Los_Angeles"

    occurred_at = datetime(2026, 3, 10, 19, 0, tzinfo=UTC)
    # Asia/Kolkata: 2026-03-11 00:30 -> past the expiry date.
    assert occurred_at.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat() == "2026-03-11"
    # America/Los_Angeles: 2026-03-10 12:00 -> still on it.
    assert (
        occurred_at.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
        == "2026-03-10"
    )

    variant_id = uuid4()
    rule_id = uuid4()
    regimen = client.post(
        "/api/v1/regimens",
        headers=manager,
        json={
            "profile_id": profile["id"],
            "medication_id": medication["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": str(variant_id),
                        "label": "One tablet",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "elapsed_interval",
                        "rule_id": str(rule_id),
                        "dose_variant_id": str(variant_id),
                        "anchor_utc": occurred_at.isoformat(),
                        "every_minutes": str(60 * 24 * 30),
                    }
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "elapsed",
            "start_at": (occurred_at - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    schedule = client.get(
        "/api/v1/schedule",
        headers=manager,
        params={
            "window_start": (occurred_at - timedelta(hours=1)).isoformat(),
            "window_end": (occurred_at + timedelta(hours=1)).isoformat(),
        },
    )
    assert schedule.status_code == 200, schedule.text
    occurrence = next(
        item for item in schedule.json() if item["regimen_id"] == regimen.json()["id"]
    )

    dose = client.post(
        "/api/v1/doses",
        headers=manager,
        json={
            "regimen_id": regimen.json()["id"],
            "occurrence_id": occurrence["occurrence_id"],
            "scheduled_at": occurrence["scheduled_at"],
            "expected_revision": 0,
            "action": "taken",
            "occurred_at": occurred_at.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert dose.status_code == 201, dose.text

    with db.session_scope() as session:
        event = session.scalars(select(DoseEvent)).one()
        # Judged in the household zone the lot had expired, so nothing was
        # drawn from it and the household is asked to reconcile. Judged in the
        # profile's zone it would have read as usable and been consumed.
        assert event.inventory_status == "needs_stock_reconciliation"
        remaining = session.scalars(select(StockLot)).one()
        assert remaining.quantity == Decimal("10")


def test_anchor_archival_ignores_regimens_whose_course_has_ended(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)

    def create_anchor(label: str) -> str:
        response = client.post(
            "/api/v1/routines/anchors",
            headers=household["headers"],
            json={
                "profile_id": household["profile"]["id"],
                "label": label,
                "default_local_time": "20:00:00",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def create_relative_regimen(anchor_id: str, start_at: datetime, end_at: datetime) -> None:
        variant_id = str(uuid4())
        response = client.post(
            "/api/v1/regimens",
            headers=household["headers"],
            json={
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "schedule": {
                    "version": 2,
                    "dose_variants": [{
                        "variant_id": variant_id,
                        "label": "After routine",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }],
                    "rules": [{
                        "kind": "relative",
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": anchor_id,
                        "offset_minutes": 30,
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": start_at.date().isoformat(),
                        },
                    }],
                },
                "home_timezone": "Asia/Kolkata",
                "start_at": start_at.isoformat(),
                "end_at": end_at.isoformat(),
                "acknowledge_concurrent": True,
            },
        )
        assert response.status_code == 201, response.text

    upcoming_anchor = create_anchor("Upcoming course")
    create_relative_regimen(
        upcoming_anchor,
        now + timedelta(days=7),
        now + timedelta(days=14),
    )
    blocked = client.delete(
        f"/api/v1/routines/anchors/{upcoming_anchor}",
        headers=household["headers"],
    )
    assert blocked.status_code == 409, blocked.text

    ended_anchor = create_anchor("Ended course")
    create_relative_regimen(
        ended_anchor,
        now - timedelta(days=30),
        now - timedelta(days=1),
    )
    archived = client.delete(
        f"/api/v1/routines/anchors/{ended_anchor}",
        headers=household["headers"],
    )
    assert archived.status_code == 204, archived.text


def test_regimen_response_reports_prescribed_dose_separately_from_inventory_use(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    variant_id = str(uuid4())
    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [{
                    "variant_id": variant_id,
                    "label": "Half strength",
                    "prescribed_quantity": "10",
                    "prescribed_unit": "mg",
                    "inventory_quantity": "2",
                    "inventory_unit": "tablet",
                }],
                "rules": [{
                    "kind": "calendar",
                    "dose_variant_id": variant_id,
                    "local_times": ["08:00"],
                    "recurrence": {
                        "kind": "daily",
                        "anchor_date": (datetime.now(UTC) - timedelta(days=1))
                        .date()
                        .isoformat(),
                    },
                }],
            },
            "home_timezone": "Asia/Kolkata",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["dose_quantity"] == "10"
    assert created.json()["dose_unit"] == "mg"

    listed = client.get("/api/v1/regimens", headers=household["headers"])
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json() if item["id"] == created.json()["id"])
    assert row["dose_quantity"] == "10"
    assert row["dose_unit"] == "mg"
