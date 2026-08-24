from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient


def _upload(
    client: TestClient,
    headers: dict[str, str],
    profile_id: str,
    content: bytes,
) -> dict:
    response = client.post(
        "/api/v1/documents",
        params={"profile_id": profile_id, "document_type": "prescription"},
        headers={
            **headers,
            "Content-Type": "text/plain",
            "X-DoseHearth-Filename": "prescription.txt",
        },
        content=content,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_document_bytes_are_encrypted_and_downloaded_with_verified_digest(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "documents"
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(root))
    clear = b"Metformin 500 mg, one tablet with breakfast"
    document = _upload(
        client,
        household["headers"],
        household["profile"]["id"],
        clear,
    )

    stored = list(root.rglob("*.dhdoc"))
    assert len(stored) == 1
    assert stored[0].read_bytes() != clear
    assert clear not in stored[0].read_bytes()

    response = client.get(
        f"/api/v1/documents/{document['id']}/content",
        headers=household["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.content == clear
    digest = base64.b64encode(hashlib.sha256(clear).digest()).decode("ascii")
    assert response.headers["Content-Digest"] == f"sha-256=:{digest}:"
    assert response.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response.headers["Cache-Control"] == "private, no-store"


def test_local_text_extraction_creates_review_only_fields(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    document = _upload(
        client,
        household["headers"],
        household["profile"]["id"],
        b"Amma: Metformin 500 mg. Take one tablet at 08:00.",
    )

    extracted = client.post(
        f"/api/v1/documents/{document['id']}/extract",
        headers=household["headers"],
        json={"use_structured_model": False, "locale": "en"},
    )
    assert extracted.status_code == 200, extracted.text
    assert extracted.json()["status"] == "succeeded"
    assert extracted.json()["engine"] == "builtin_text"

    fields = client.get(
        f"/api/v1/documents/{document['id']}/fields",
        headers=household["headers"],
    ).json()
    assert len(fields) == 1
    assert fields[0]["field_key"] == "document_text"
    assert fields[0]["review_status"] == "pending"
    warning = fields[0]["warnings"][0].lower()
    assert "human" in warning or "review" in warning
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []


def test_prescription_requires_field_review_approval_and_explicit_activation(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    document = _upload(
        client,
        household["headers"],
        household["profile"]["id"],
        b"Reviewed prescription source",
    )
    required = {
        "subject": "Amma",
        "medication_exact_wording": household["medication"]["exact_wording"],
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "schedule": {"kind": "fixed", "local_times": ["08:00"]},
    }
    for field_key, value in required.items():
        created = client.post(
            f"/api/v1/documents/{document['id']}/fields",
            headers=household["headers"],
            json={"field_key": field_key, "raw_text": str(value), "candidate": value},
        )
        assert created.status_code == 201, created.text
        reviewed = client.post(
            f"/api/v1/documents/{document['id']}/fields/{created.json()['id']}/review",
            headers=household["headers"],
            json={"decision": "confirmed"},
        )
        assert reviewed.status_code == 200, reviewed.text

    draft = client.post(
        f"/api/v1/documents/{document['id']}/prescription-draft",
        headers=household["headers"],
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["status"] == "draft"
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []

    regimen_payload = {
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "instructions_as_written": "Take one tablet at 08:00",
        "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
        "home_timezone": "Asia/Kolkata",
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "start_at": datetime.now(UTC).isoformat(),
    }
    premature = client.post(
        f"/api/v1/prescriptions/{draft.json()['id']}/activate",
        headers=household["headers"],
        json={"regimen": regimen_payload},
    )
    assert premature.status_code == 409

    approved = client.post(
        f"/api/v1/prescriptions/{draft.json()['id']}/approve",
        headers=household["headers"],
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []

    activated = client.post(
        f"/api/v1/prescriptions/{draft.json()['id']}/activate",
        headers=household["headers"],
        json={"regimen": regimen_payload},
    )
    assert activated.status_code == 201, activated.text
    assert activated.json()["prescription_version_id"] == draft.json()["id"]


def test_upload_rejects_declared_type_mismatch_and_duplicate_content(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    mismatch = client.post(
        "/api/v1/documents",
        params={
            "profile_id": household["profile"]["id"],
            "document_type": "prescription",
        },
        headers={**household["headers"], "Content-Type": "application/pdf"},
        content=b"not a pdf",
    )
    assert mismatch.status_code == 422

    content = b"same immutable source"
    _upload(client, household["headers"], household["profile"]["id"], content)
    duplicate = client.post(
        "/api/v1/documents",
        params={
            "profile_id": household["profile"]["id"],
            "document_type": "prescription",
        },
        headers={**household["headers"], "Content-Type": "text/plain"},
        content=content,
    )
    assert duplicate.status_code == 409


def test_upload_stream_is_bounded_before_document_storage(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "documents"
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(root))
    monkeypatch.setenv("DOSEHEARTH_MAX_DOCUMENT_MB", "1")

    response = client.post(
        "/api/v1/documents",
        params={
            "profile_id": household["profile"]["id"],
            "document_type": "prescription",
        },
        headers={**household["headers"], "Content-Type": "text/plain"},
        content=b"x" * (1024 * 1024 + 1),
    )

    assert response.status_code == 413
    assert not root.exists()


def test_delegated_mobile_capture_can_add_untrusted_ocr_but_not_review_it(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    invited = client.post(
        "/api/v1/members",
        headers=household["headers"],
        json={
            "login_name": "document-caregiver",
            "display_name": "Document caregiver",
            "role": "caregiver",
            "initial_password": "caregiver-handover-password",
        },
    )
    assert invited.status_code == 201, invited.text
    grant = client.post(
        f"/api/v1/members/{invited.json()['account_id']}/profile-grants",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "actions": ["view_documents", "upload_documents"],
            "record_categories": ["documents"],
        },
    )
    assert grant.status_code == 200, grant.text
    login = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "document-caregiver",
            "password": "caregiver-handover-password",
        },
    )
    caregiver = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=caregiver,
        json={
            "current_password": "caregiver-handover-password",
            "new_password": "caregiver-private-password",
        },
    )
    assert changed.status_code == 204
    login = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "document-caregiver",
            "password": "caregiver-private-password",
        },
    )
    caregiver = {"Authorization": f"Bearer {login.json()['access_token']}"}

    document = _upload(
        client,
        caregiver,
        household["profile"]["id"],
        b"Mobile on-device OCR source",
    )
    proposal = client.post(
        f"/api/v1/documents/{document['id']}/fields",
        headers=caregiver,
        json={
            "field_key": "document_text",
            "raw_text": "Mobile proposal",
            "candidate": "Mobile proposal",
            "warnings": ["Untrusted on-device OCR proposal"],
        },
    )
    assert proposal.status_code == 201, proposal.text
    assert proposal.json()["review_status"] == "pending"
    review = client.post(
        f"/api/v1/documents/{document['id']}/fields/{proposal.json()['id']}/review",
        headers=caregiver,
        json={"decision": "confirmed"},
    )
    assert review.status_code == 403
