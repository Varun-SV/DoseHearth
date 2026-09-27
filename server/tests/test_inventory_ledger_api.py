from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.access_models import ProfileAccessGrant
from dosehearth.models import InventoryTransaction

STRONG = "a-sufficiently-long-password"
OWN = "another-sufficiently-long-one"


def _invite(client: TestClient, manager: dict[str, str], name: str, role: str) -> dict:
    response = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": name,
            "display_name": name.title(),
            "role": role,
            "initial_password": STRONG,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _activate(client: TestClient, name: str) -> dict[str, str]:
    login = client.post("/api/v1/auth/login", json={"login_name": name, "password": STRONG})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": STRONG, "new_password": OWN},
    )
    assert changed.status_code == 204, changed.text
    login = client.post("/api/v1/auth/login", json={"login_name": name, "password": OWN})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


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


def test_caregiver_granted_manage_inventory_can_create_and_adjust_lots(
    client: TestClient,
    manager: dict[str, str],
    household: dict,
    fixed_regimen: dict,
) -> None:
    """A manager can delegate `manage_inventory` to a caregiver via a
    profile grant; the endpoint's role gate must not reject the caregiver
    before that grant is even consulted. A regimen (`fixed_regimen`) is
    required for the medication to fall within a caregiver's accessible
    scope at all -- medication access derives from the profile's existing
    regimens, independent of this fix."""

    account = _invite(client, manager, "care", "caregiver")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_inventory", "manage_inventory"],
            "record_categories": ["inventory"],
        },
    )
    assert granted.status_code == 200, granted.text
    caregiver = _activate(client, "care")

    created = client.post(
        "/api/v1/inventory/lots",
        headers=caregiver,
        json={
            "medication_id": household["medication"]["id"],
            "quantity": "5",
            "canonical_unit": "tablet",
        },
    )
    assert created.status_code == 201, created.text

    adjusted = client.post(
        f"/api/v1/inventory/lots/{created.json()['id']}/adjust",
        headers=caregiver,
        json={"quantity_delta": "-1", "transaction_type": "correction"},
    )
    assert adjusted.status_code == 200, adjusted.text
    assert adjusted.json()["quantity"] == "4"


def test_granting_a_guest_manage_inventory_is_rejected(
    client: TestClient, manager: dict[str, str], household: dict
) -> None:
    """`manage_inventory` sits behind `RequireCaregiver`, which rejects a
    guest before the per-profile capability is ever consulted, so such a
    grant could never be exercised. The grant API refuses it up front
    instead of letting the manager believe it took effect."""

    account = _invite(client, manager, "guest", "guest")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_inventory", "manage_inventory"],
            "record_categories": ["inventory"],
        },
    )
    assert granted.status_code == 422, granted.text
    assert "manage_inventory" in granted.json()["detail"]

    # The read-only part of the same grant is still accepted on its own.
    allowed = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_inventory"],
            "record_categories": ["inventory"],
        },
    )
    assert allowed.status_code == 200, allowed.text


def test_guest_cannot_manage_inventory_even_if_a_grant_carries_it(
    client: TestClient, manager: dict[str, str], household: dict
) -> None:
    """Defence in depth. The grant API now refuses to create this state, so
    write it straight to the database the way a grant stored by an older
    build would look, and confirm the endpoint itself still keeps guests
    out via `RequireCaregiver` rather than relying on the grant being
    well-formed."""

    account = _invite(client, manager, "guest", "guest")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_inventory"],
            "record_categories": ["inventory"],
        },
    )
    assert granted.status_code == 200, granted.text
    with db.get_session_factory()() as session, session.begin():
        grant = session.scalar(
            select(ProfileAccessGrant).where(
                ProfileAccessGrant.account_id == UUID(account["account_id"]),
            )
        )
        assert grant is not None
        grant.actions = ["view_inventory", "manage_inventory"]

    guest = _activate(client, "guest")
    created = client.post(
        "/api/v1/inventory/lots",
        headers=guest,
        json={
            "medication_id": household["medication"]["id"],
            "quantity": "5",
            "canonical_unit": "tablet",
        },
    )
    assert created.status_code == 403
