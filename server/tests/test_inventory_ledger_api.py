from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.models import InventoryTransaction


def test_manual_adjustment_is_visible_in_auditable_ledger(
    client: TestClient, household: dict
) -> None:
    lot = household["lot"]
    response = client.post(
        f"/api/v1/inventory/lots/{lot['id']}/adjust",
        headers=household["headers"],
        json={
            "quantity_delta": "-1",
            "transaction_type": "correction",
            "note": "Counted one strip less during cabinet check",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["quantity"] == "2"

    history = client.get(
        "/api/v1/inventory/transactions", headers=household["headers"]
    )
    assert history.status_code == 200, history.text
    rows = history.json()
    correction = next(item for item in rows if item["transaction_type"] == "correction")
    assert correction["stock_lot_id"] == lot["id"]
    assert Decimal(correction["quantity_delta"]) == Decimal("-1")
    assert Decimal(correction["quantity_before"]) == Decimal("3")
    assert Decimal(correction["quantity_after"]) == Decimal("2")
    assert correction["actor_display_name"] == "Manager"
    assert correction["note"] == "Counted one strip less during cabinet check"

    with db.session_scope() as session:
        stored = session.scalars(
            select(InventoryTransaction).where(
                InventoryTransaction.id == UUID(correction["id"])
            )
        ).one()
        assert stored.note == "Counted one strip less during cabinet check"


def test_opening_stock_records_actor_snapshots_and_note(
    client: TestClient, manager: dict[str, str], household: dict
) -> None:
    created = client.post(
        "/api/v1/inventory/lots",
        headers=manager,
        json={
            "medication_id": household["medication"]["id"],
            "quantity": "12",
            "canonical_unit": "tablet",
            "batch_number": "B-17",
            "location": "Kitchen cabinet",
            "note": "New pharmacy purchase",
        },
    )
    assert created.status_code == 201, created.text

    history = client.get(
        "/api/v1/inventory/transactions",
        headers=manager,
        params={"stock_lot_id": created.json()["id"]},
    ).json()
    assert len(history) == 1
    row = history[0]
    assert row["transaction_type"] == "purchase"
    assert Decimal(row["quantity_before"]) == Decimal("0")
    assert Decimal(row["quantity_after"]) == Decimal("12")
    assert row["actor_display_name"] == "Manager"
    assert row["note"] == "New pharmacy purchase"
