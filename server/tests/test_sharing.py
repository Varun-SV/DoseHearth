from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi.testclient import TestClient

from dosehearth import db
from dosehearth.models import ShareGrant, ShareTokenDirectory


def test_expiring_share_returns_a_precomputed_selective_projection_and_can_be_revoked(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    created = client.post(
        "/api/v1/shares",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "categories": ["medications", "schedule"],
            "expires_in_hours": 2,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["token"] not in body["id"]
    assert body["relative_url"].endswith(body["token"])

    with db.session_scope() as session:
        grant = session.get(ShareGrant, UUID(body["id"]))
        assert grant is not None
        assert grant.token_hash != body["token"]
        assert len(grant.token_hash) == 64
        assert session.get(ShareTokenDirectory, grant.token_hash) is not None

    public = client.get(body["relative_url"])
    assert public.status_code == 200, public.text
    projection = public.json()
    assert projection["schema"] == "dosehearth-emergency-card-v1"
    assert projection["profile"]["display_name"] == household["profile"]["display_name"]
    assert projection["medications"][0]["exact_wording"] == household["medication"][
        "exact_wording"
    ]
    assert projection["regimens"][0]["id"] == fixed_regimen["id"]
    assert "inventory" not in projection
    assert "recorded_dose_history" not in projection
    assert "document_index" not in projection

    revoked = client.delete(f"/api/v1/shares/{body['id']}", headers=household["headers"])
    assert revoked.status_code == 204, revoked.text
    assert client.get(body["relative_url"]).status_code == 404
    with db.session_scope() as session:
        grant = session.get(ShareGrant, UUID(body["id"]))
        assert grant is not None and grant.status == "revoked"
        assert session.get(ShareTokenDirectory, grant.token_hash) is None


def test_public_json_share_has_no_store_cache_headers(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    """The unauthenticated JSON projection can contain medications, dose
    history, inventory, and document metadata, so it must not be cached by
    a browser or intermediary past the grant's revocation/expiry -- the
    same requirement already enforced on the print view."""

    del fixed_regimen
    created = client.post(
        "/api/v1/shares",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "categories": ["medications", "schedule"],
        },
    ).json()
    response = client.get(created["relative_url"])
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_public_print_view_escapes_content_and_has_no_inline_script(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    del fixed_regimen
    created = client.post(
        "/api/v1/shares",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "categories": ["medications", "schedule"],
        },
    ).json()
    response = client.get(f"{created['relative_url']}/print")
    assert response.status_code == 200, response.text
    assert response.headers["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    )
    assert "onclick=" not in response.text
    assert "<script" not in response.text
    assert "browser's print command" in response.text


def test_public_print_view_renders_every_selected_category(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    del fixed_regimen
    created = client.post(
        "/api/v1/shares",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "categories": [
                "medications",
                "schedule",
                "dose_history",
                "inventory",
                "documents",
            ],
        },
    ).json()

    response = client.get(f"{created['relative_url']}/print")

    assert response.status_code == 200, response.text
    for heading in (
        "Medications",
        "Current instructions",
        "Recorded dose history",
        "Inventory",
        "Document index",
    ):
        assert f"<h2>{heading}</h2>" in response.text
    assert household["medication"]["exact_wording"] in response.text


def test_authenticated_emergency_card_is_administrative_and_minimal(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    response = client.get(
        f"/api/v1/emergency-card/{household['profile']['id']}",
        headers=household["headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["administrative_only"] is True
    assert body["regimens"][0]["id"] == fixed_regimen["id"]
    assert "inventory" not in body
    assert "recorded_dose_history" not in body


def test_emergency_projection_excludes_a_regimen_after_its_effective_end(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    del fixed_regimen
    medication = client.post(
        "/api/v1/medications",
        headers=household["headers"],
        json={"exact_wording": "Ended medicine", "canonical_unit": "tablet"},
    )
    assert medication.status_code == 201, medication.text
    now = datetime.now(UTC)
    ended = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": medication.json()["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "start_at": (now - timedelta(days=2)).isoformat(),
            "end_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert ended.status_code == 201, ended.text

    response = client.get(
        f"/api/v1/emergency-card/{household['profile']['id']}",
        headers=household["headers"],
    )

    assert response.status_code == 200, response.text
    assert all(item["id"] != ended.json()["id"] for item in response.json()["regimens"])
    assert all(
        item["exact_wording"] != "Ended medicine"
        for item in response.json()["medications"]
    )


def test_invalid_public_tokens_are_indistinguishable(client: TestClient) -> None:
    short = client.get("/api/v1/public/shares/not-a-token")
    plausible = client.get("/api/v1/public/shares/" + "a" * 43)
    assert short.status_code == plausible.status_code == 404
    assert short.json() == plausible.json() == {"detail": "share not found"}
