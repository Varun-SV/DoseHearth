from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

import dosehearth.routers.travel as travel_router
from dosehearth import db
from dosehearth.models import Profile


def _create_travel_local_regimen(
    client: TestClient,
    household: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "fixed",
                "local_times": ["08:00", "20:00"],
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_home_regimen(
    client: TestClient,
    household: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "fixed",
                "local_times": ["09:00", "21:00"],
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            "acknowledge_concurrent": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_today_uses_home_timezone_until_travel_is_explicitly_recorded(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get("/api/v1/schedule/today", headers=household["headers"])

    assert response.status_code == 200, response.text
    assert response.json()
    assert {item["timezone"] for item in response.json()} == {"Asia/Kolkata"}


def test_today_can_omit_only_unresolved_travel_local_occurrences(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    travel = _create_travel_local_regimen(client, household)
    home = _create_home_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"omit_unresolved_travel_local": "true"},
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    regimen_ids = {item["regimen_id"] for item in scheduled}
    assert home["id"] in regimen_ids
    assert travel["id"] not in regimen_ids


def test_today_keeps_a_travel_local_regimen_whose_context_is_verified_when_omitting(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """omit_unresolved_travel_local must only drop travel-local regimens
    that are genuinely unresolved. A profile with a persisted, applicable
    TravelContext should be projected the normal way, not filtered out
    just because its regimen kind is travel_local."""

    travel = _create_travel_local_regimen(client, household)
    home = _create_home_regimen(client, household)
    now = datetime.now(UTC)
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": (now - timedelta(days=1)).isoformat(),
            "effective_until": (now + timedelta(days=2)).isoformat(),
            "note": "Verified before travel",
        },
    )
    assert context.status_code == 201, context.text

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"omit_unresolved_travel_local": "true"},
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    regimen_ids = {item["regimen_id"] for item in scheduled}
    assert home["id"] in regimen_ids
    assert travel["id"] in regimen_ids
    travel_items = [item for item in scheduled if item["regimen_id"] == travel["id"]]
    assert travel_items
    assert all(item["timezone"] == "Europe/London" for item in travel_items)


def test_today_rejects_unscoped_travel_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"travel_timezone": "Europe/London"},
    )

    assert response.status_code == 422
    assert "profile_id is required" in response.json()["detail"]


def test_today_accepts_profile_scoped_verified_travel_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={
            "profile_id": household["profile"]["id"],
            "travel_timezone": "Europe/London",
        },
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    assert all(item["timezone"] == "Europe/London" for item in scheduled)


def test_persisted_travel_context_drives_schedule_without_request_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)
    regimens = client.get("/api/v1/regimens", headers=household["headers"]).json()
    assert regimens[0]["travel_context_unresolved"] is True
    now = datetime.now(UTC)
    payload = {
        "profile_id": household["profile"]["id"],
        "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=1)).isoformat(),
        "effective_until": (now + timedelta(days=2)).isoformat(),
        "note": "Verified before travel",
    }
    preview = client.post(
        "/api/v1/travel-contexts/preview",
        headers=household["headers"],
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()
    # A shift can move a boundary occurrence outside the preview window.
    # Such a before-only row has no after timestamp or timezone.
    moved = [item for item in preview.json() if item["after_scheduled_at"] is not None]
    assert moved
    assert {item["after_timezone"] for item in moved} == {"Europe/London"}
    for item in preview.json():
        if item["after_scheduled_at"] is None:
            assert item["after_timezone"] is None
            assert item["before_scheduled_at"] is not None
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json=payload,
    )
    assert context.status_code == 201, context.text
    regimens = client.get("/api/v1/regimens", headers=household["headers"]).json()
    assert regimens[0]["travel_context_unresolved"] is False

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"profile_id": household["profile"]["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()
    assert {item["timezone"] for item in response.json()} == {"Europe/London"}

    # Dose validation regenerates the occurrence from the persisted travel
    # context. Client-supplied UTC metadata is not trusted or required.
    target = min(
        response.json(),
        key=lambda item: abs(
            datetime.fromisoformat(item["scheduled_at"]).timestamp() - now.timestamp()
        ),
    )
    logged = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "action": "skipped",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert logged.status_code == 201, logged.text
    assert datetime.fromisoformat(logged.json()["scheduled_at"]) == datetime.fromisoformat(
        target["scheduled_at"]
    )


def test_travel_local_projection_resolves_boundary_slot_independent_of_query_window(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """A dose whose home-zone and travel-zone instants straddle a travel
    context's start must resolve to the same instant no matter what window
    the caller queries. A wide query spanning the whole day sees both the
    home interpretation (before the context starts) and the travel
    interpretation (after) and must keep the earlier, real one; a narrower
    query that starts only after the context boundary must reach that same
    resolution instead of "resurrecting" the slot as a fresh, later dose."""

    start = datetime(2026, 1, 1, tzinfo=UTC)
    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["12:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "timezone_behavior": "travel_local",
            "start_at": start.isoformat(),
        },
    )
    assert created.status_code == 201, created.text

    boundary_day = datetime(2026, 3, 1, tzinfo=UTC)
    transition = boundary_day.replace(hour=15)
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Etc/GMT+6",
            "effective_from": transition.isoformat(),
            "effective_until": (transition + timedelta(days=5)).isoformat(),
            "note": "test",
        },
    )
    assert context.status_code == 201, context.text

    slot = "2026-03-01T12:00:00"
    home_instant = boundary_day.replace(hour=12)

    wide = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": boundary_day.isoformat(),
            "window_end": (boundary_day + timedelta(days=1)).isoformat(),
        },
    )
    assert wide.status_code == 200, wide.text
    wide_matches = [item for item in wide.json() if item["nominal_slot"] == slot]
    assert len(wide_matches) == 1, wide.json()
    assert datetime.fromisoformat(wide_matches[0]["scheduled_at"]) == home_instant

    narrow = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": transition.isoformat(),
            "window_end": (boundary_day + timedelta(days=1)).isoformat(),
        },
    )
    assert narrow.status_code == 200, narrow.text
    # The slot already resolved to the earlier home instant, which is
    # before this narrower window even starts -- it must not reappear as a
    # brand new dose scheduled at the later travel-zone instant.
    narrow_matches = [item for item in narrow.json() if item["nominal_slot"] == slot]
    assert narrow_matches == [], narrow.json()


def test_travel_contexts_for_one_profile_cannot_overlap(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    first = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": now.isoformat(),
            "effective_until": (now + timedelta(days=4)).isoformat(),
        },
    )
    assert first.status_code == 201, first.text
    overlap = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/Paris",
            "effective_from": (now + timedelta(days=2)).isoformat(),
            "effective_until": (now + timedelta(days=5)).isoformat(),
        },
    )
    assert overlap.status_code == 409



def test_travel_context_creation_rechecks_archival_after_locking(
    client: TestClient,
    household: dict[str, Any],
    monkeypatch: Any,
) -> None:
    """The profile is read after its travel-write serialization point."""

    real_lock = travel_router._lock_profile_travel_contexts

    def archive_then_lock(session: Any, household_id: UUID, profile_id: UUID) -> None:
        # Model another manager's archival committing before this request takes
        # its profile lock.  Loading the profile after the lock must see it.
        with db.session_scope() as other_session:
            other_session.get(Profile, profile_id).archived_at = datetime.now(UTC)
        real_lock(session, household_id, profile_id)

    monkeypatch.setattr(
        travel_router, "_lock_profile_travel_contexts", archive_then_lock
    )

    response = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": datetime.now(UTC).isoformat(),
        },
    )
    assert response.status_code == 409
    assert "archived profile" in response.json()["detail"]
def test_eastbound_travel_transition_does_not_drop_the_days_dose(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """Travelling east compresses the day: the travel-zone instant for a slot
    lands *before* the transition while the home-zone instant lands *after*
    it. Each travel segment only generates occurrences inside its own
    [start, end) window, so without care neither segment claims that slot and
    the dose disappears entirely -- no occurrence id, no reminder, no missed
    marker, and no way to record it. The mirror-image westbound case produces
    a duplicate instead, which the earliest-wins merge already resolves."""

    start = datetime(2026, 1, 1, tzinfo=UTC)
    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["12:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "timezone_behavior": "travel_local",
            "start_at": start.isoformat(),
        },
    )
    assert created.status_code == 201, created.text

    boundary_day = datetime(2026, 3, 1, tzinfo=UTC)
    # Etc/GMT-6 is UTC+6 (POSIX inverts the sign): six hours *ahead* of home.
    # 06:00Z is that day's dose in the travel zone, 12:00Z in the home zone,
    # and the transition sits between them.
    transition = boundary_day.replace(hour=9)
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Etc/GMT-6",
            "effective_from": transition.isoformat(),
            "effective_until": (transition + timedelta(days=5)).isoformat(),
            "note": "eastbound",
        },
    )
    assert context.status_code == 201, context.text

    response = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": (boundary_day - timedelta(days=1)).isoformat(),
            "window_end": (boundary_day + timedelta(days=2)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    slots = [item["nominal_slot"] for item in response.json()]

    # The day before and the day after are present; the transition day must
    # not be the one day that silently vanishes.
    assert "2026-02-28T12:00:00" in slots, slots
    assert "2026-03-02T12:00:00" in slots, slots
    assert "2026-03-01T12:00:00" in slots, slots


def test_travel_warning_covers_requested_horizon_and_excludes_prn(client, household):
    regimen = _create_travel_local_regimen(client, household)
    now = datetime.now(UTC)
    context = client.post("/api/v1/travel-contexts", headers=household["headers"], json={
        "profile_id": household["profile"]["id"], "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=2)).isoformat(),
        "effective_until": (now + timedelta(days=2)).isoformat(),
    })
    assert context.status_code == 201, context.text
    params = {"window_start": now.isoformat(), "window_end": (now + timedelta(days=60)).isoformat()}
    rows = client.get("/api/v1/regimens", headers=household["headers"], params=params).json()
    assert rows[0]["travel_context_unresolved"] is True
    from dosehearth.models import Regimen
    with db.session_scope() as session:
        row = session.get(Regimen, UUID(regimen["id"]))
        plan = dict(row.schedule_rule)
        plan["rules"] = [{
            "kind": "prn", "rule_id": str(uuid4()),
            "dose_variant_id": plan["dose_variants"][0]["variant_id"],
            "max_doses": 2, "rolling_window_hours": "24",
        }]
        row.schedule_rule = plan
    rows = client.get("/api/v1/regimens", headers=household["headers"], params=params).json()
    assert rows[0]["travel_context_unresolved"] is False


def test_backdated_travel_cannot_move_a_resolved_occurrence(client, household):
    regimen = _create_travel_local_regimen(client, household)
    now = datetime.now(UTC)
    params = {"window_start": (now - timedelta(days=1)).isoformat(), "window_end": now.isoformat()}
    doses = client.get("/api/v1/schedule", headers=household["headers"], params=params).json()
    target = next(dose for dose in doses if dose["regimen_id"] == regimen["id"])
    recorded = client.post("/api/v1/doses", headers=household["headers"], json={
        "regimen_id": regimen["id"], "occurrence_id": target["occurrence_id"],
        "scheduled_at": target["scheduled_at"], "action": "skipped",
        "occurred_at": now.isoformat(), "device_id": str(uuid4()), "device_sequence": 1,
    })
    assert recorded.status_code == 201, recorded.text
    context = client.post("/api/v1/travel-contexts", headers=household["headers"], json={
        "profile_id": household["profile"]["id"], "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=2)).isoformat(),
    })
    assert context.status_code == 409, context.text
    doses = client.get("/api/v1/schedule", headers=household["headers"], params=params).json()
    assert next(d for d in doses if d["occurrence_id"] == target["occurrence_id"])[
        "scheduled_at"
    ] == target["scheduled_at"]


def test_verified_travel_projection_is_independent_of_window_start(client, household):
    from sqlalchemy import select

    from dosehearth.models import Account, Regimen, TravelContext
    from dosehearth.schedule_context import _verified_travel_occurrences

    created = _create_travel_local_regimen(client, household)
    boundary = datetime(2026, 9, 10, 4, tzinfo=UTC)
    with db.session_scope() as session:
        regimen = session.get(Regimen, UUID(created["id"]))
        regimen.start_at = boundary - timedelta(days=2)
        # Move the daily recurrence onto the backdated start too, otherwise it
        # yields no dates in this window and the comparison below is [] == [].
        regimen.schedule_rule["rules"][0]["recurrence"]["anchor_date"] = (
            (boundary - timedelta(days=2)).date().isoformat()
        )
        for zone, start, end in [
            ("Asia/Kolkata", boundary - timedelta(days=2), boundary),
            ("Europe/London", boundary, None),
        ]:
            session.add(TravelContext(
                household_id=regimen.household_id, profile_id=regimen.profile_id,
                timezone=zone, effective_from=start, effective_until=end,
                verified_by=session.scalar(select(Account.id)),
            ))
        session.flush()
        end = boundary + timedelta(days=1)
        wide = _verified_travel_occurrences(
            session, regimen, boundary - timedelta(days=1), end, now=boundary
        )
        narrow = _verified_travel_occurrences(session, regimen, boundary, end, now=boundary)
        # Guard the comparison against silently degrading to [] == [] again.
        assert wide and narrow
        assert [(d.occurrence_id, d.scheduled_at) for d in narrow] == [
            (d.occurrence_id, d.scheduled_at) for d in wide if boundary <= d.scheduled_at < end
        ]



def test_verified_travel_omission_keeps_an_eastbound_boundary_occurrence(
    client: TestClient, household: dict[str, Any]
) -> None:
    """A contiguous eastbound transition retains only its provable boundary dose."""

    from sqlalchemy import select

    from dosehearth.models import Account, Regimen, TravelContext
    from dosehearth.schedule_context import _verified_travel_occurrences

    created = _create_travel_local_regimen(client, household)
    boundary = datetime(2026, 1, 2, tzinfo=UTC)
    window_start = boundary + timedelta(hours=12)
    window_end = boundary + timedelta(hours=20)
    with db.session_scope() as session:
        regimen = session.get(Regimen, UUID(created["id"]))
        assert regimen is not None
        # Keep home distinct from both verified zones.  A normal home-zone
        # fallback would produce 17:00 UTC and must not leak into omit mode.
        regimen.home_timezone = "America/Anchorage"
        regimen.start_at = boundary - timedelta(days=2)
        rule = regimen.schedule_rule["rules"][0]
        rule["local_times"] = ["08:00"]
        # The regimen was created "yesterday", so its daily recurrence is
        # anchored there. Without moving the anchor onto the backdated start
        # the rule generates no dates at all near the boundary, and every
        # assertion below passes or fails for the wrong reason.
        rule["recurrence"]["anchor_date"] = (boundary - timedelta(days=2)).date().isoformat()
        account_id = session.scalar(select(Account.id))
        assert account_id is not None
        session.add_all([
            TravelContext(
                household_id=regimen.household_id, profile_id=regimen.profile_id,
                timezone="America/Los_Angeles",
                effective_from=boundary - timedelta(days=2),
                effective_until=boundary, verified_by=account_id,
            ),
            TravelContext(
                household_id=regimen.household_id, profile_id=regimen.profile_id,
                timezone="Asia/Tokyo", effective_from=boundary,
                effective_until=None, verified_by=account_id,
            ),
        ])
        session.flush()
        occurrences = _verified_travel_occurrences(
            session, regimen, window_start, window_end, now=boundary
        )

    assert len(occurrences) == 1
    assert occurrences[0].scheduled_at == boundary + timedelta(hours=16)
    assert occurrences[0].timezone == "America/Los_Angeles"
