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


def test_two_drafts_for_the_same_profile_get_distinct_version_numbers(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """create_prescription_draft computes the next version_number as
    MAX(version_number) + 1 for the profile. Without locking the profile row
    first, two drafts created back to back for the same profile could each
    read the same max and collide on the unique (household_id, profile_id,
    version_number) constraint instead of getting 1 and 2."""

    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    required = {
        "subject": "Amma",
        "medication_exact_wording": household["medication"]["exact_wording"],
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "schedule": {"kind": "fixed", "local_times": ["08:00"]},
    }
    version_numbers = []
    for index in range(2):
        document = _upload(
            client,
            household["headers"],
            household["profile"]["id"],
            f"Reviewed prescription source {index}".encode(),
        )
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
        version_numbers.append(draft.json()["version_number"])

    assert version_numbers == [1, 2]


def _reviewed_prescription_draft(
    client: TestClient,
    household: dict,
    tmp_path: Path,
    monkeypatch,
    *,
    schedule: dict,
    subject: str = "Amma",
) -> dict:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    document = _upload(
        client,
        household["headers"],
        household["profile"]["id"],
        b"Reviewed prescription source",
    )
    required = {
        "subject": subject,
        "medication_exact_wording": household["medication"]["exact_wording"],
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "schedule": schedule,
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
    approved = client.post(
        f"/api/v1/prescriptions/{draft.json()['id']}/approve",
        headers=household["headers"],
    )
    assert approved.status_code == 200, approved.text
    return draft.json()


def test_activation_rejects_a_schedule_that_diverges_from_the_approved_one(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """A prescription reviewed and approved for 08:00 must not be
    activatable at a different time just because the dose quantity and
    unit still match."""

    draft = _reviewed_prescription_draft(
        client,
        household,
        tmp_path,
        monkeypatch,
        schedule={"kind": "fixed", "local_times": ["08:00"]},
    )

    mismatched_time = client.post(
        f"/api/v1/prescriptions/{draft['id']}/activate",
        headers=household["headers"],
        json={
            "regimen": {
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "schedule_rule": {"kind": "fixed", "local_times": ["09:00"]},
                "home_timezone": "Asia/Kolkata",
                "dose_quantity": "1",
                "dose_unit": "tablet",
                "start_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    assert mismatched_time.status_code == 409, mismatched_time.text
    assert "schedule" in mismatched_time.json()["detail"]
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []


def test_activation_compares_fractional_intervals_exactly(
    client: TestClient, household: dict, monkeypatch, tmp_path: Path
) -> None:
    anchor = datetime.now(UTC).isoformat()
    draft = _reviewed_prescription_draft(
        client,
        household,
        tmp_path,
        monkeypatch,
        schedule={"kind": "interval", "every_hours": "4.1", "anchor_utc": anchor},
    )
    variant_id = "11111111-1111-1111-1111-111111111111"

    def activate(minutes: str):
        return client.post(
            f"/api/v1/prescriptions/{draft['id']}/activate",
            headers=household["headers"],
            json={
                "regimen": {
                    "profile_id": household["profile"]["id"],
                    "medication_id": household["medication"]["id"],
                    "home_timezone": "UTC",
                    "timezone_behavior": "elapsed",
                    "start_at": anchor,
                    "schedule": {
                        "version": 2,
                        "dose_variants": [
                            {
                                "variant_id": variant_id,
                                "label": "Reviewed dose",
                                "prescribed_quantity": "1",
                                "prescribed_unit": "tablet",
                                "inventory_quantity": "1",
                                "inventory_unit": "tablet",
                            }
                        ],
                        "rules": [
                            {
                                "kind": "elapsed_interval",
                                "dose_variant_id": variant_id,
                                "anchor_utc": anchor,
                                "every_minutes": minutes,
                            }
                        ],
                    },
                }
            },
        )

    # Decimal equality accepts 246 for 246.0 without tolerating a real change.
    changed = activate("245.99999999999997")
    assert changed.status_code == 409, changed.text
    assert "schedule" in changed.json()["detail"]
    exact = activate("246")
    assert exact.status_code == 201, exact.text
    assert exact.json()["prescription_version_id"] == draft["id"]


def test_activation_rejects_an_extra_unapproved_dose_variant(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Only dose_variants[0] was checked against the approved dose, so a
    second, unreviewed variant could previously ride along on activation."""

    draft = _reviewed_prescription_draft(
        client,
        household,
        tmp_path,
        monkeypatch,
        schedule={"kind": "fixed", "local_times": ["08:00"]},
    )
    variant_id = "11111111-1111-1111-1111-111111111111"
    extra_variant_id = "22222222-2222-2222-2222-222222222222"

    extra_variant = client.post(
        f"/api/v1/prescriptions/{draft['id']}/activate",
        headers=household["headers"],
        json={
            "regimen": {
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "schedule": {
                    "version": 2,
                    "dose_variants": [
                        {
                            "variant_id": variant_id,
                            "label": "Approved dose",
                            "prescribed_quantity": "1",
                            "prescribed_unit": "tablet",
                            "inventory_quantity": "1",
                            "inventory_unit": "tablet",
                        },
                        {
                            "variant_id": extra_variant_id,
                            "label": "Unapproved extra dose",
                            "prescribed_quantity": "2",
                            "prescribed_unit": "tablet",
                            "inventory_quantity": "2",
                            "inventory_unit": "tablet",
                        },
                    ],
                    "rules": [
                        {
                            "kind": "calendar",
                            "dose_variant_id": variant_id,
                            "local_times": ["08:00"],
                            "recurrence": {
                                "kind": "daily",
                                "anchor_date": datetime.now(UTC).date().isoformat(),
                                "interval": 1,
                            },
                        }
                    ],
                },
                "home_timezone": "Asia/Kolkata",
                "start_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    assert extra_variant.status_code == 409, extra_variant.text
    assert "dose variant" in extra_variant.json()["detail"]
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []


def test_activation_rejects_a_reviewed_subject_that_does_not_match_the_profile(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """The document's profile_id is only where it was uploaded, set before
    any review happens. Approving a prescription whose reviewed "subject"
    field names someone else must not let activation proceed as if the
    human review had actually confirmed the person -- that is the whole
    point of the mandatory subject field."""

    draft = _reviewed_prescription_draft(
        client,
        household,
        tmp_path,
        monkeypatch,
        schedule={"kind": "fixed", "local_times": ["08:00"]},
        subject="Someone Else",
    )

    activation = client.post(
        f"/api/v1/prescriptions/{draft['id']}/activate",
        headers=household["headers"],
        json={
            "regimen": {
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
                "home_timezone": "Asia/Kolkata",
                "dose_quantity": "1",
                "dose_unit": "tablet",
                "start_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    assert activation.status_code == 409, activation.text
    assert "subject" in activation.json()["detail"]
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []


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

    other_profile = client.post(
        "/api/v1/profiles", headers=household["headers"],
        json={"display_name": "Second profile", "profile_type": "adult"},
    )
    assert other_profile.status_code == 201, other_profile.text
    other = _upload(client, household["headers"], other_profile.json()["id"], content)
    assert other["profile_id"] == other_profile.json()["id"]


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
