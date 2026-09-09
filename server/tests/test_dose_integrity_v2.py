"""Cross-device dose resolution and inventory compensation invariants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.migrations.versions.f6c2d8a9b410_schedule_v2_and_dose_integrity import (
    _legacy_fixed_id,
)
from dosehearth.models import InventoryTransaction, StockLot


def _target(client: TestClient, household: dict, regimen_id: str) -> dict:
    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    return next(item for item in schedule if item["regimen_id"] == regimen_id)


def _resolve(
    client: TestClient,
    household: dict,
    target: dict,
    *,
    action: str,
    device_id: str,
    sequence: int,
    expected_revision: int = 0,
):
    return client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "occurrence_kind": "scheduled",
            "rule_id": target["rule_id"],
            "dose_variant_id": target["dose_variant_id"],
            "scheduled_at": target["scheduled_at"],
            "expected_revision": expected_revision,
            "action": action,
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": device_id,
            "device_sequence": sequence,
        },
    )


def test_two_devices_cannot_consume_the_same_occurrence_twice(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    target = _target(client, household, fixed_regimen["id"])
    first = _resolve(
        client,
        household,
        target,
        action="taken",
        device_id="10000000-0000-0000-0000-000000000001",
        sequence=1,
    )
    assert first.status_code == 201, first.text

    stale = _resolve(
        client,
        household,
        target,
        action="taken",
        device_id="20000000-0000-0000-0000-000000000002",
        sequence=1,
    )
    assert stale.status_code == 409
    assert "revision conflict" in stale.json()["detail"]

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        consumes = list(
            session.scalars(
                select(InventoryTransaction).where(
                    InventoryTransaction.transaction_type == "consume"
                )
            )
        )
    assert lot.quantity == Decimal("2.9")
    assert len(consumes) == 1


@pytest.mark.parametrize("legacy_first", [True, False])
def test_dose_log_accepts_a_pre_upgrade_v1_occurrence_identity(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
    legacy_first: bool,
) -> None:
    """A client that queued a dose offline before this household's schedule
    was migrated from V1 to V2 replays it, once it reconnects, carrying the
    occurrence identity V1 would have derived and no scheduled_at (a V1
    client never sent one). The current V2-derived occurrence_id will never
    match that legacy identity, so the server must recognize it as a legacy
    identity for one of today's candidates rather than always 422 it."""

    target = _target(client, household, fixed_regimen["id"])
    legacy_id = _legacy_fixed_id(
        UUID(target["regimen_id"]),
        datetime.fromisoformat(target["nominal_local"]),
        target["timezone"],
        datetime.fromisoformat(target["scheduled_at"]),
    )
    assert str(legacy_id) != target["occurrence_id"]

    payload = {
            "regimen_id": target["regimen_id"],
            "occurrence_id": str(legacy_id) if legacy_first else target["occurrence_id"],
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": "30000000-0000-0000-0000-000000000003",
            "device_sequence": 1,
    }
    response = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["occurrence_id"] == target["occurrence_id"]
    assert body["rule_id"] == target["rule_id"]
    assert body["dose_variant_id"] == target["dose_variant_id"]
    assert body["scheduled_at"] == target["scheduled_at"]
    assert body["nominal_slot"] == target["nominal_local"]
    assert _target(client, household, fixed_regimen["id"])["status"] == "taken"

    replay = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert replay.status_code == 201, replay.text
    assert replay.json()["duplicate"] is True
    assert replay.json()["id"] == body["id"]

    other_id = target["occurrence_id"] if legacy_first else str(legacy_id)
    stale = client.post(
        "/api/v1/doses", headers=household["headers"],
        json={**payload, "occurrence_id": other_id, "device_sequence": 2},
    )
    assert stale.status_code == 409, stale.text
    assert "revision conflict" in stale.json()["detail"]

    corrected = client.post(
        "/api/v1/doses", headers=household["headers"],
        json={
            **payload, "occurrence_id": other_id, "device_sequence": 2,
            "expected_revision": 1, "action": "skipped",
        },
    )
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["occurrence_id"] == target["occurrence_id"]
    assert corrected.json()["supersedes_event_id"] == body["id"]
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("3")
        consumes = session.scalars(select(InventoryTransaction).where(
            InventoryTransaction.transaction_type == "consume"
        )).all()
        assert len(consumes) == 1


def test_taken_to_skipped_is_append_only_and_compensates_stock(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    target = _target(client, household, fixed_regimen["id"])
    taken = _resolve(
        client,
        household,
        target,
        action="taken",
        device_id="30000000-0000-0000-0000-000000000003",
        sequence=1,
    )
    skipped = _resolve(
        client,
        household,
        target,
        action="skipped",
        device_id="40000000-0000-0000-0000-000000000004",
        sequence=1,
        expected_revision=1,
    )

    assert taken.json()["revision"] == 1
    assert skipped.status_code == 201, skipped.text
    assert skipped.json()["revision"] == 2
    assert skipped.json()["supersedes_event_id"] == taken.json()["id"]
    assert skipped.json()["inventory_status"] == "compensated"

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        transactions = list(
            session.scalars(select(InventoryTransaction).order_by(InventoryTransaction.created_at))
        )
    assert lot.quantity == Decimal("3")
    consume = next(item for item in transactions if item.transaction_type == "consume")
    correction = next(
        item
        for item in transactions
        if item.transaction_type == "correction" and item.dose_event_id is not None
    )
    assert correction.reverses_transaction_id == consume.id

    schedule = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    current = next(item for item in schedule if item["occurrence_id"] == target["occurrence_id"])
    assert current["status"] == "skipped"


def test_arbitrary_scheduled_occurrence_id_is_rejected_without_stock_change(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    response = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": fixed_regimen["id"],
            "occurrence_id": str(uuid4()),
            "occurrence_kind": "scheduled",
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "scheduled_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert response.status_code == 422
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("3")


def test_device_sequence_retry_must_match_the_original_payload(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    target = _target(client, household, fixed_regimen["id"])
    device_id = "70000000-0000-4000-8000-000000000007"
    occurred_at = datetime.now(UTC).isoformat()
    payload = {
        "regimen_id": target["regimen_id"],
        "occurrence_id": target["occurrence_id"],
        "scheduled_at": target["scheduled_at"],
        "action": "skipped",
        "occurred_at": occurred_at,
        "device_id": device_id,
        "device_sequence": 1,
    }
    first = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert first.status_code == 201, first.text
    replay = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert replay.status_code == 201
    assert replay.json()["duplicate"] is True

    collision = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={**payload, "action": "refused"},
    )
    assert collision.status_code == 409
    assert "different dose-event payload" in collision.json()["detail"]


def test_client_event_id_retry_survives_a_new_device_sequence_without_double_stock(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    target = _target(client, household, fixed_regimen["id"])
    event_id = str(uuid4())
    payload = {
        "event_id": event_id,
        "regimen_id": target["regimen_id"],
        "occurrence_id": target["occurrence_id"],
        "scheduled_at": target["scheduled_at"],
        "expected_revision": 0,
        "action": "taken",
        "occurred_at": datetime.now(UTC).isoformat(),
        "device_id": "71000000-0000-4000-8000-000000000007",
        "device_sequence": 1,
    }
    first = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert first.status_code == 201, first.text
    replay = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={**payload, "device_sequence": 2},
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == event_id
    assert replay.json()["duplicate"] is True

    reconstructed_native_retry = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            **payload,
            "device_sequence": 3,
            # A native action record can outlive its local outbox acknowledgement.
            # Reconstructing it from the refreshed schedule sees the current
            # revision, but the immutable event ID and semantic payload are the
            # same accepted action rather than a new correction.
            "expected_revision": 1,
        },
    )
    assert reconstructed_native_retry.status_code == 201, reconstructed_native_retry.text
    assert reconstructed_native_retry.json()["id"] == event_id
    assert reconstructed_native_retry.json()["duplicate"] is True

    with db.session_scope() as session:
        lot = session.scalars(select(StockLot)).one()
        consumes = list(
            session.scalars(
                select(InventoryTransaction).where(
                    InventoryTransaction.transaction_type == "consume"
                )
            )
        )
    assert lot.quantity == Decimal("2.9")
    assert len(consumes) == 1


def test_client_scheduled_time_is_not_authoritative_metadata(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    target = _target(client, household, fixed_regimen["id"])
    forged = datetime.fromisoformat(target["scheduled_at"]) + timedelta(hours=1)
    response = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "scheduled_at": forged.isoformat(),
            "action": "skipped",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert response.status_code == 201, response.text
    assert datetime.fromisoformat(response.json()["scheduled_at"]) == datetime.fromisoformat(
        target["scheduled_at"]
    )


def test_prn_occurrences_must_use_the_client_generated_uuid4_space(
    client: TestClient,
    household: dict,
) -> None:
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 4,
                "rolling_window_hours": "24",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "start_at": datetime.now(UTC).isoformat(),
        },
    ).json()
    occurrence_id = uuid5(UUID("956d9a52-f891-5f89-9cb8-e4fbb3a35f3d"), "scheduled")
    response = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen["id"],
            "occurrence_id": str(occurrence_id),
            "occurrence_kind": "prn",
            "action": "skipped",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert response.status_code == 422
    assert "UUIDv4" in response.json()["detail"]


def test_inventory_failure_persists_until_a_manager_reconciles_it(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    with db.session_scope() as session:
        session.scalars(select(StockLot)).one().quantity = Decimal(0)

    target = _target(client, household, fixed_regimen["id"])
    response = _resolve(
        client,
        household,
        target,
        action="taken",
        device_id="50000000-0000-0000-0000-000000000005",
        sequence=1,
    )
    assert response.json()["inventory_status"] == "needs_stock_reconciliation"

    attention = client.get("/api/v1/doses/attention", headers=household["headers"]).json()
    assert [item["occurrence_id"] for item in attention] == [target["occurrence_id"]]

    marked = client.post(
        f"/api/v1/doses/attention/{target['occurrence_id']}/mark-reconciled",
        headers=household["headers"],
        json={"note": "Count corrected through the stock ledger"},
    )
    assert marked.status_code == 200
    assert marked.json()["inventory_status"] == "manually_reconciled"
    correction = _resolve(
        client, household, target, action="skipped", device_id=str(uuid4()),
        sequence=1, expected_revision=1,
    )
    assert correction.status_code == 201, correction.text
    assert correction.json()["inventory_status"] == "not_required"
    assert client.get("/api/v1/doses/attention", headers=household["headers"]).json() == []


def test_prescribed_strength_and_inventory_consumption_are_independent(
    client: TestClient,
    household: dict,
) -> None:
    variant_id = str(uuid4())
    rule_id = str(uuid4())
    now = datetime.now(UTC)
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
                        "label": "10 mg (two tablets)",
                        "prescribed_quantity": "10",
                        "prescribed_unit": "mg",
                        "inventory_quantity": "2",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "rule_id": rule_id,
                        "dose_variant_id": variant_id,
                        "local_times": ["12:00"],
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": now.date().isoformat(),
                        },
                    }
                ],
            },
            "home_timezone": "UTC",
            "start_at": now.isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["dose_quantity"] == "10"
    assert response.json()["dose_unit"] == "mg"
    target = _target(client, household, response.json()["id"])
    assert target["prescribed_quantity"] == "10"
    assert target["prescribed_unit"] == "mg"
    assert target["inventory_quantity"] == "2"
    assert target["inventory_unit"] == "tablet"

    resolved = _resolve(
        client,
        household,
        target,
        action="taken",
        device_id="60000000-0000-0000-0000-000000000006",
        sequence=1,
    )
    assert resolved.status_code == 201, resolved.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("2.8")


def test_lot_expiry_is_checked_against_the_active_travel_context(
    client: TestClient,
    household: dict,
) -> None:
    """A taken dose near a date boundary must check lot expiry against the
    profile's verified travel context, not its stored/home timezone. The
    profile here is Asia/Kolkata (UTC+5:30); at the chosen instant that
    local date is still the lot's expiry date, but a travel context in a
    zone further ahead of UTC has already rolled over to the next day.
    Before the fix this consumed already-expired stock; after the fix it
    must be flagged for reconciliation instead."""

    medication = client.post(
        "/api/v1/medications",
        headers=household["headers"],
        json={
            "exact_wording": "Boundary med 100mg tablet",
            "canonical_unit": "tablet",
            "dose_form": "tablet",
        },
    ).json()
    client.post(
        "/api/v1/inventory/lots",
        headers=household["headers"],
        json={
            "medication_id": medication["id"],
            "quantity": "5",
            "canonical_unit": "tablet",
            "expires_on": "2026-03-01",
        },
    )
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": medication["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": "2026-02-01T00:00:00Z",
        },
    ).json()
    target = _target(client, household, regimen["id"])

    # 2026-03-01T17:00:00Z is still 2026-03-01 in Asia/Kolkata (UTC+5:30),
    # the lot's expiry date, but already 2026-03-02 in a zone eight hours
    # ahead of UTC.
    occurred_at = datetime(2026, 3, 1, 17, 0, tzinfo=UTC)
    travel = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Etc/GMT-8",
            "effective_from": (occurred_at - timedelta(days=1)).isoformat(),
            "effective_until": (occurred_at + timedelta(days=1)).isoformat(),
            "note": "Verified before travel",
        },
    )
    assert travel.status_code == 201, travel.text

    response = client.post(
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
            "action": "taken",
            "occurred_at": occurred_at.isoformat(),
            "device_id": "70000000-0000-0000-0000-000000000007",
            "device_sequence": 1,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["inventory_status"] == "needs_stock_reconciliation"


@pytest.mark.parametrize("boundary", ["start", "end", "stop"])
def test_new_prn_administration_respects_effective_period(client, household, boundary):
    from dosehearth.models import Regimen

    now = datetime.now(UTC)
    response = client.post("/api/v1/regimens", headers=household["headers"], json={
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "schedule_rule": {"kind": "prn", "max_doses": 4, "rolling_window_hours": "24"},
        "dose_quantity": "1", "dose_unit": "tablet", "home_timezone": "UTC",
        "start_at": (now - timedelta(days=2)).isoformat(),
    })
    assert response.status_code == 201, response.text
    regimen_id = response.json()["id"]
    with db.session_scope() as session:
        regimen = session.get(Regimen, UUID(regimen_id))
        if boundary == "start":
            regimen.start_at = now - timedelta(hours=1)
        elif boundary == "end":
            regimen.end_at = now - timedelta(hours=1)
        else:
            regimen.status = "stopped"
            regimen.stopped_at = now - timedelta(hours=1)
    payload = {
        "regimen_id": regimen_id, "occurrence_id": str(uuid4()), "occurrence_kind": "prn",
        "action": "skipped", "device_id": str(uuid4()), "device_sequence": 1,
        "occurred_at": (now - timedelta(hours=2) if boundary == "start" else now).isoformat(),
    }
    rejected = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert rejected.status_code == 422, rejected.text
    assert "effective period" in rejected.json()["detail"]
    payload["occurred_at"] = (
        now if boundary == "start" else now - timedelta(hours=2)
    ).isoformat()
    accepted = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert accepted.status_code == 201, accepted.text
    payload.update(action="refused", expected_revision=1, device_sequence=2)
    correction = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert correction.status_code == 201, correction.text


def test_prescription_consumption_policy_controls_correction_transitions(
    client, household, fixed_regimen
):
    from dosehearth.models import Regimen

    with db.session_scope() as session:
        regimen = session.get(Regimen, UUID(fixed_regimen["id"]))
        regimen.schedule_rule = {
            **regimen.schedule_rule, "inventory_consuming_actions": ["taken", "vomited"]
        }
    target = _target(client, household, fixed_regimen["id"])
    expected_quantities = [Decimal("2.9"), Decimal("2.9"), Decimal("3"), Decimal("2.9")]
    for revision, (action, quantity) in enumerate(zip(
        ["vomited", "taken", "skipped", "vomited"], expected_quantities, strict=True
    )):
        result = _resolve(
            client, household, target, action=action, device_id=str(uuid4()),
            sequence=1, expected_revision=revision,
        )
        assert result.status_code == 201, result.text
        with db.session_scope() as session:
            assert session.scalars(select(StockLot)).one().quantity == quantity
