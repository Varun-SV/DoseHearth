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
    assert attention[0]["profile_name"] == "Amma"
    assert attention[0]["medication_wording"] == "Metformin 500mg tablet"
    assert attention[0]["inventory_quantity"] == "1"
    assert attention[0]["inventory_unit"] == "tablet"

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


def test_lot_expiry_uses_the_household_timezone_during_travel(
    client: TestClient,
    household: dict,
) -> None:
    """Household inventory expiry follows the configured household timezone,
    even when a profile has a verified travel context in another zone."""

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

    # This instant is still on the lot's expiry date in the household's
    # Asia/Kolkata timezone but on the next date in the travel timezone.
    # The household inventory policy therefore still treats this lot as usable.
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
    assert response.json()["inventory_status"] == "applied"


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



def test_inventory_consuming_prn_outcomes_enforce_prn_limits(client, household) -> None:
    """A consuming PRN outcome counts until it is corrected away."""

    from dosehearth.models import Regimen

    now = datetime.now(UTC)
    created = client.post("/api/v1/regimens", headers=household["headers"], json={
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "schedule_rule": {"kind": "prn", "max_doses": 1, "rolling_window_hours": "24"},
        "dose_quantity": "1", "dose_unit": "tablet", "home_timezone": "UTC",
        "start_at": (now - timedelta(hours=1)).isoformat(),
    })
    assert created.status_code == 201, created.text
    regimen_id = created.json()["id"]
    with db.session_scope() as session:
        regimen = session.get(Regimen, UUID(regimen_id))
        assert regimen is not None
        regimen.schedule_rule = {
            **regimen.schedule_rule, "inventory_consuming_actions": ["taken", "vomited"]
        }

    first_occurrence_id = str(uuid4())
    first_device_id = str(uuid4())
    payload = {
        "regimen_id": regimen_id, "occurrence_kind": "prn", "action": "taken",
        "occurred_at": now.isoformat(), "device_sequence": 1,
        "occurrence_id": first_occurrence_id, "device_id": first_device_id,
    }
    first = client.post("/api/v1/doses", headers=household["headers"], json=payload)
    assert first.status_code == 201, first.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("2.9")

    # A consuming-to-consuming correction is still a single administration:
    # it must not spend stock twice or free a PRN slot.
    consuming_correction = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            **payload,
            "action": "vomited",
            "expected_revision": 1,
            "device_sequence": 2,
        },
    )
    assert consuming_correction.status_code == 201, consuming_correction.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("2.9")

    # The current occurrence state, rather than any historical consuming
    # action, drives the limit. Correcting it away restores stock and makes
    # room for a new administration.
    correction = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            **payload,
            "action": "skipped",
            "expected_revision": 2,
            "device_sequence": 3,
        },
    )
    assert correction.status_code == 201, correction.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("3")

    permitted = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen_id,
            "occurrence_kind": "prn",
            "occurrence_id": str(uuid4()),
            "action": "vomited",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert permitted.status_code == 201, permitted.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("2.9")

    rejected = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen_id,
            "occurrence_kind": "prn",
            "occurrence_id": str(uuid4()),
            "action": "vomited",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert rejected.status_code == 409, rejected.text
    with db.session_scope() as session:
        assert session.scalars(select(StockLot)).one().quantity == Decimal("2.9")

def _seed_file_sqlite_household(client: TestClient) -> dict:
    setup = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Concurrent SQLite Household",
            "default_timezone": "Asia/Kolkata",
            "manager_login_name": "sqlite-manager",
            "manager_display_name": "SQLite Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert setup.status_code == 201, setup.text
    headers = {"Authorization": f"Bearer {setup.json()['access_token']}"}
    profile = client.post(
        "/api/v1/profiles",
        headers=headers,
        json={"display_name": "Amma", "profile_type": "adult", "timezone": "Asia/Kolkata"},
    )
    assert profile.status_code == 201, profile.text
    medication = client.post(
        "/api/v1/medications",
        headers=headers,
        json={
            "exact_wording": "Metformin 500mg tablet",
            "canonical_unit": "tablet",
            "dose_form": "tablet",
            "unit_conversions": [],
        },
    )
    assert medication.status_code == 201, medication.text
    return {"headers": headers, "profile": profile.json(), "medication": medication.json()}


def test_sqlite_serializes_distinct_prn_administrations(tmp_path, monkeypatch) -> None:
    """Two PRN UUIDs cannot both pass max_doses=1 on file-backed SQLite."""

    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from dosehearth import services
    from dosehearth.api import app
    from dosehearth.models import DoseEvent, Regimen
    from dosehearth.services import ServiceError, record_dose

    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'prn-race.sqlite3'}")
    db.configure(engine)
    try:
        with TestClient(app) as file_client:
            household = _seed_file_sqlite_household(file_client)
            now = datetime.now(UTC)
            created = file_client.post(
                "/api/v1/regimens",
                headers=household["headers"],
                json={
                    "profile_id": household["profile"]["id"],
                    "medication_id": household["medication"]["id"],
                    "schedule_rule": {"kind": "prn", "max_doses": 1, "rolling_window_hours": "24"},
                    "dose_quantity": "1",
                    "dose_unit": "tablet",
                    "home_timezone": "UTC",
                    "start_at": (now - timedelta(hours=1)).isoformat(),
                },
            )
            assert created.status_code == 201, created.text
            regimen_id = UUID(created.json()["id"])

            entered = Event()
            release = Event()
            real_effective_taken_times = services._effective_taken_times

            def hold_first_policy_check(*args, **kwargs):
                if not entered.is_set():
                    entered.set()
                    assert release.wait(timeout=5), "test did not release the first writer"
                return real_effective_taken_times(*args, **kwargs)

            monkeypatch.setattr(services, "_effective_taken_times", hold_first_policy_check)

            def attempt(device_id):
                try:
                    with db.session_scope() as session:
                        regimen = session.get(Regimen, regimen_id)
                        assert regimen is not None
                        return record_dose(
                            session,
                            household_id=regimen.household_id,
                            actor_account_id=None,
                            regimen=regimen,
                            occurrence_id=uuid4(),
                            occurrence_kind="prn",
                            rule_id=None,
                            dose_variant_id=None,
                            scheduled_at=None,
                            expected_revision=0,
                            action="taken",
                            occurred_at=now,
                            device_id=device_id,
                            device_sequence=1,
                        )
                except ServiceError as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(attempt, uuid4())
                assert entered.wait(timeout=5)
                second = pool.submit(attempt, uuid4())
                release.set()
                outcomes = [first.result(timeout=5), second.result(timeout=5)]

            successes = [item for item in outcomes if not isinstance(item, ServiceError)]
            conflicts = [item for item in outcomes if isinstance(item, ServiceError)]
            assert len(successes) == 1
            assert len(conflicts) == 1
            assert conflicts[0].status_code == 409
            with db.session_scope() as session:
                assert len(list(session.scalars(select(DoseEvent)))) == 1
    finally:
        engine.dispose()


def test_sqlite_serializes_early_dose_and_routine_override(tmp_path, monkeypatch) -> None:
    """An override sees an early resolution instead of racing past it on SQLite."""

    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from zoneinfo import ZoneInfo

    from dosehearth import services
    from dosehearth.api import app
    from dosehearth.models import Regimen
    from dosehearth.routers import routines as routine_router
    from dosehearth.services import ServiceError, record_dose

    engine = db.create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'routine-race.sqlite3'}")
    db.configure(engine)
    try:
        with TestClient(app) as file_client:
            household = _seed_file_sqlite_household(file_client)
            now = datetime.now(UTC)
            local_day = (now + timedelta(days=1)).astimezone(
                ZoneInfo("Asia/Kolkata")
            ).date()
            anchor = file_client.post(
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
            created = file_client.post(
                "/api/v1/regimens",
                headers=household["headers"],
                json={
                    "profile_id": household["profile"]["id"],
                    "medication_id": household["medication"]["id"],
                    "schedule": {
                        "version": 2,
                        "dose_variants": [{
                            "variant_id": variant_id,
                            "label": "After dinner",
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
                            "recurrence": {"kind": "daily", "anchor_date": local_day.isoformat()},
                        }],
                    },
                    "home_timezone": "Asia/Kolkata",
                    "start_at": now.isoformat(),
                },
            )
            assert created.status_code == 201, created.text
            regimen_id = created.json()["id"]
            schedule = file_client.get(
                "/api/v1/schedule",
                headers=household["headers"],
                params={
                    "window_start": now.isoformat(),
                    "window_end": (now + timedelta(days=3)).isoformat(),
                },
            )
            assert schedule.status_code == 200, schedule.text
            target = next(item for item in schedule.json() if item["regimen_id"] == regimen_id)

            entered = Event()
            release = Event()
            override_started = Event()
            real_resolve = services._resolve_dose_occurrence
            real_lock_anchor = routine_router.lock_anchor

            def hold_first_resolution(*args, **kwargs):
                if not entered.is_set():
                    entered.set()
                    assert release.wait(timeout=5), "test did not release the dose writer"
                return real_resolve(*args, **kwargs)

            def mark_override_start(*args, **kwargs):
                override_started.set()
                return real_lock_anchor(*args, **kwargs)

            monkeypatch.setattr(services, "_resolve_dose_occurrence", hold_first_resolution)
            monkeypatch.setattr(routine_router, "lock_anchor", mark_override_start)

            def resolve_early():
                try:
                    with db.session_scope() as session:
                        regimen = session.get(Regimen, UUID(regimen_id))
                        assert regimen is not None
                        return record_dose(
                            session,
                            household_id=regimen.household_id,
                            actor_account_id=None,
                            regimen=regimen,
                            occurrence_id=UUID(target["occurrence_id"]),
                            # The schedule response carries no occurrence_kind
                            # field; this target is a relative-rule occurrence.
                            occurrence_kind="scheduled",
                            rule_id=UUID(target["rule_id"]),
                            dose_variant_id=UUID(target["dose_variant_id"]),
                            scheduled_at=datetime.fromisoformat(target["scheduled_at"]),
                            expected_revision=0,
                            action="skipped",
                            occurred_at=now,
                            device_id=uuid4(),
                            device_sequence=1,
                        )
                except ServiceError as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as pool:
                dose = pool.submit(resolve_early)
                assert entered.wait(timeout=5)
                override = pool.submit(
                    file_client.post,
                    f"/api/v1/routines/anchors/{anchor_id}/overrides",
                    headers=household["headers"],
                    json={"local_date": local_day.isoformat(), "local_time": "21:00:00"},
                )
                assert override_started.wait(timeout=5)
                release.set()
                dose_result = dose.result(timeout=5)
                override_result = override.result(timeout=5)

            assert not isinstance(dose_result, ServiceError)
            assert override_result.status_code == 409, override_result.text
            assert override_result.json()["detail"] in {
                "cannot change a routine override for an already resolved dose",
                "another routine update is in progress; refresh and retry",
            }
    finally:
        engine.dispose()
