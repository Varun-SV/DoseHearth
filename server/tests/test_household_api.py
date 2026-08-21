"""Profiles, medications, regimen lifecycle, schedule projection, and dose logging."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.models import InventoryTransaction, StockLot

DEVICE = "11111111-1111-1111-1111-111111111111"


def _log(
    client: TestClient,
    headers: dict[str, str],
    regimen_id: str,
    occurrence_id: str,
    *,
    action: str = "taken",
    sequence: int = 1,
    occurred_at: datetime | None = None,
) -> Any:
    return client.post(
        "/api/v1/doses",
        headers=headers,
        json={
            "regimen_id": regimen_id,
            "occurrence_id": occurrence_id,
            "action": action,
            "occurred_at": (occurred_at or datetime.now(UTC)).isoformat(),
            "device_id": DEVICE,
            "device_sequence": sequence,
        },
    )


def test_setup_creates_a_profile_for_the_manager(
    client: TestClient, manager: dict[str, str]
) -> None:
    profiles = client.get("/api/v1/profiles", headers=manager).json()
    assert [item["display_name"] for item in profiles] == ["Manager"]


def test_profile_archive_is_soft(client: TestClient, household: dict) -> None:
    profile_id = household["profile"]["id"]
    assert (
        client.delete(f"/api/v1/profiles/{profile_id}", headers=household["headers"]).status_code
        == 204
    )

    visible = client.get("/api/v1/profiles", headers=household["headers"]).json()
    assert profile_id not in [item["id"] for item in visible]

    archived = client.get(
        "/api/v1/profiles", headers=household["headers"], params={"include_archived": True}
    ).json()
    assert profile_id in [item["id"] for item in archived]


def test_medication_records_wording_exactly(client: TestClient, household: dict) -> None:
    assert household["medication"]["exact_wording"] == "Metformin 500mg tablet"


def test_new_regimen_will_not_silently_replace_an_active_one(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    body = {
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "schedule_rule": {"kind": "fixed", "local_times": ["09:00"]},
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "home_timezone": "Asia/Kolkata",
        "start_at": datetime.now(UTC).isoformat(),
    }
    conflict = client.post("/api/v1/regimens", headers=household["headers"], json=body)
    assert conflict.status_code == 409
    assert "silently" in conflict.json()["detail"]


def test_explicit_supersession_stops_the_previous_regimen(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["09:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": datetime.now(UTC).isoformat(),
            "supersedes_regimen_id": fixed_regimen["id"],
        },
    )
    assert response.status_code == 201

    everything = client.get(
        "/api/v1/regimens", headers=household["headers"], params={"include_stopped": True}
    ).json()
    by_id = {item["id"]: item for item in everything}
    assert by_id[fixed_regimen["id"]]["status"] == "stopped"
    assert by_id[response.json()["id"]]["status"] == "active"


def test_concurrent_regimens_require_acknowledgement(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["13:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": datetime.now(UTC).isoformat(),
            "acknowledge_concurrent": True,
        },
    )
    assert response.status_code == 201
    active = client.get("/api/v1/regimens", headers=household["headers"]).json()
    assert len(active) == 2


def test_stopped_regimen_stops_producing_occurrences(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    assert client.get("/api/v1/schedule/today", headers=household["headers"]).json()

    client.post(
        f"/api/v1/regimens/{fixed_regimen['id']}/stop",
        headers=household["headers"],
        json={"reason": "course finished"},
    )
    remaining = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    future = [
        item
        for item in remaining
        if datetime.fromisoformat(item["scheduled_at"]) > datetime.now(UTC)
    ]
    assert future == []


def test_today_reports_status_for_each_occurrence(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    assert schedule
    assert {item["status"] for item in schedule} <= {"upcoming", "due", "overdue"}
    assert all(item["medication_wording"] == "Metformin 500mg tablet" for item in schedule)
    assert all(item["profile_name"] == "Amma" for item in schedule)


def test_logging_a_dose_marks_the_occurrence_taken(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    target = schedule[0]

    response = _log(
        client,
        household["headers"],
        fixed_regimen["id"],
        target["occurrence_id"],
        occurred_at=datetime.fromisoformat(target["scheduled_at"]),
    )
    assert response.status_code == 201
    assert response.json()["inventory_applied"] is True

    updated = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    match = next(item for item in updated if item["occurrence_id"] == target["occurrence_id"])
    assert match["status"] == "taken"
    assert match["recorded_action"] == "taken"


def test_replaying_an_offline_outbox_does_not_double_count(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    """The mobile client retries its outbox; a retry must not consume stock twice."""

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    occurrence = schedule[0]["occurrence_id"]
    occurred_at = datetime.now(UTC)

    first = _log(
        client,
        household["headers"],
        fixed_regimen["id"],
        occurrence,
        occurred_at=occurred_at,
    )
    assert first.json()["duplicate"] is False

    second = _log(
        client,
        household["headers"],
        fixed_regimen["id"],
        occurrence,
        occurred_at=occurred_at,
    )
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]

    with db.session_scope() as session:
        consumptions = list(
            session.scalars(
                select(InventoryTransaction).where(
                    InventoryTransaction.transaction_type == "consume"
                )
            )
        )
    assert len(consumptions) == 1


def test_confirmed_dose_decrements_stock_through_packaging_conversion(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    """One tablet out of a 10-tablet strip leaves 2.9 strips, exactly."""

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    _log(client, household["headers"], fixed_regimen["id"], schedule[0]["occurrence_id"])

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        assert lot.quantity == Decimal("2.9")


def test_skipped_dose_leaves_stock_untouched(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    """Safety rule: stock moves on a confirmed dose, never on a schedule."""

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    response = _log(
        client,
        household["headers"],
        fixed_regimen["id"],
        schedule[0]["occurrence_id"],
        action="skipped",
    )
    assert response.json()["inventory_applied"] is False

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        assert lot.quantity == Decimal("3")


def test_dose_is_recorded_even_when_stock_is_short(
    client: TestClient, household: dict, fixed_regimen: dict
) -> None:
    """The person took the medicine. A stale count must not erase that fact."""

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        lot.quantity = Decimal("0")

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    response = _log(client, household["headers"], fixed_regimen["id"], schedule[0]["occurrence_id"])

    assert response.status_code == 201
    assert response.json()["action"] == "taken"
    assert response.json()["inventory_applied"] is False


def test_dose_logging_is_scoped_to_the_household(client: TestClient, household: dict) -> None:
    missing = _log(
        client,
        household["headers"],
        "00000000-0000-0000-0000-000000000000",
        "11111111-2222-3333-4444-555555555555",
    )
    assert missing.status_code == 404


def test_interval_regimen_produces_evenly_spaced_occurrences(
    client: TestClient, household: dict
) -> None:
    anchor = datetime.now(UTC).replace(microsecond=0)
    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "interval",
                "anchor_utc": anchor.isoformat(),
                "every_hours": "8",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": anchor.isoformat(),
        },
    )
    assert created.status_code == 201

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    times = sorted(datetime.fromisoformat(item["scheduled_at"]) for item in schedule)
    gaps = {(later - earlier) for earlier, later in zip(times, times[1:], strict=False)}
    assert gaps == {timedelta(hours=8)}
