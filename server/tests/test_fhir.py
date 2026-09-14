from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from dosehearth import db
from dosehearth.models import Regimen


def _resources(bundle: dict) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for entry in bundle["entry"]:
        resource = entry["resource"]
        grouped.setdefault(resource["resourceType"], []).append(resource)
    return grouped


def _record_taken(client: TestClient, household: dict, regimen_id: str) -> None:
    schedule = client.get(
        "/api/v1/schedule/today", headers=household["headers"]
    ).json()
    target = next(item for item in schedule if item["regimen_id"] == regimen_id)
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
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("version", ["R4", "R5"])
def test_fhir_export_uses_version_correct_medication_and_occurrence_fields(
    version: str,
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    _record_taken(client, household, fixed_regimen["id"])
    response = client.get(
        f"/api/v1/interoperability/fhir/{version}/profiles/"
        f"{household['profile']['id']}/export",
        headers=household["headers"],
    )
    assert response.status_code == 200, response.text
    bundle = response.json()
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "collection"
    resources = _resources(bundle)
    assert set(resources) == {
        "Patient",
        "Medication",
        "MedicationRequest",
        "MedicationAdministration",
    }

    request = resources["MedicationRequest"][0]
    administration = resources["MedicationAdministration"][0]
    expected_reference = f"urn:uuid:{household['medication']['id']}"
    if version == "R4":
        assert request["medicationReference"]["reference"] == expected_reference
        assert administration["medicationReference"]["reference"] == expected_reference
        assert "effectiveDateTime" in administration
        assert "occurrenceDateTime" not in administration
        assert "medication" not in request
    else:
        assert request["medication"]["reference"]["reference"] == expected_reference
        assert administration["medication"]["reference"]["reference"] == expected_reference
        assert "occurrenceDateTime" in administration
        assert "effectiveDateTime" not in administration
        assert "effectiveDosePeriod" in request
        assert "medicationReference" not in request
    assert request["subject"]["reference"] == f"urn:uuid:{household['profile']['id']}"
    assert request["extension"][0]["url"].endswith("/schedule-v2")
    assert administration["request"]["reference"] == f"urn:uuid:{fixed_regimen['id']}"


def test_fhir_r5_not_done_reason_is_a_codeable_concept(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    schedule = client.get(
        "/api/v1/schedule/today", headers=household["headers"]
    ).json()
    target = next(item for item in schedule if item["regimen_id"] == fixed_regimen["id"])
    skipped = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "occurrence_kind": "scheduled",
            "rule_id": target["rule_id"],
            "dose_variant_id": target["dose_variant_id"],
            "scheduled_at": target["scheduled_at"],
            "action": "skipped",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert skipped.status_code == 201, skipped.text

    bundle = client.get(
        f"/api/v1/interoperability/fhir/R5/profiles/"
        f"{household['profile']['id']}/export",
        headers=household["headers"],
    ).json()
    administration = _resources(bundle)["MedicationAdministration"][0]
    assert administration["status"] == "not-done"
    assert administration["statusReason"] == [
        {"text": "DoseHearth resolution: skipped"}
    ]


def test_fhir_export_reports_the_prescribed_dose_not_inventory_consumption(
    client: TestClient,
    household: dict,
) -> None:
    """The regimen row's dose_quantity/dose_unit columns hold the first dose
    variant's inventory consumption (RegimenCreate._normalize_schedule stores
    it there for legacy compatibility), not the prescribed dose. A
    MedicationRequest must report what the patient was actually prescribed,
    reading it from the variant rather than those columns.
    """

    variant_id = str(uuid4())
    created = client.post(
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
                        "prescribed_quantity": "2",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "0.2",
                        "inventory_unit": "strip",
                    }
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": variant_id,
                        "local_times": ["08:00"],
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": "2026-08-01",
                            "interval": 1,
                        },
                    }
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "start_at": "2026-08-01T00:00:00Z",
        },
    )
    assert created.status_code == 201, created.text
    # The API response reports the prescribed dose, same as /schedule does;
    # only the persisted compatibility columns hold the inventory amount,
    # which is exactly why the export below cannot read them.
    assert created.json()["dose_quantity"] == "2"
    assert created.json()["dose_unit"] == "tablet"

    bundle = client.get(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/export",
        headers=household["headers"],
    ).json()
    request = _resources(bundle)["MedicationRequest"][0]
    dose = request["dosageInstruction"][0]["doseAndRate"][0]["doseQuantity"]
    assert dose["value"] == 2
    assert dose["unit"] == "tablet"


def _r4_import_bundle(
    medication_wording: str,
    *,
    subject_id: str = "patient-source",
    subject_name: str = "Amma",
) -> dict:
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {
                "fullUrl": f"urn:uuid:{subject_id}",
                "resource": {
                    "resourceType": "Patient",
                    "id": subject_id,
                    "name": [{"text": subject_name}],
                },
            },
            {
                "fullUrl": "urn:uuid:medication-source",
                "resource": {
                    "resourceType": "Medication",
                    "id": "medication-source",
                    "code": {"text": medication_wording},
                },
            },
            {
                "resource": {
                    "resourceType": "MedicationRequest",
                    "id": "request-source",
                    "status": "active",
                    "intent": "order",
                    "subject": {"reference": f"urn:uuid:{subject_id}"},
                    "medicationReference": {"reference": "urn:uuid:medication-source"},
                    "dosageInstruction": [
                        {
                            "text": "Take one tablet at 08:00",
                            "doseAndRate": [
                                {"doseQuantity": {"value": 1, "unit": "tablet"}}
                            ],
                        }
                    ],
                }
            },
        ],
    }


def test_fhir_review_rejects_a_subject_that_resolves_to_another_profile(
    client: TestClient,
    household: dict,
) -> None:
    other = client.post(
        "/api/v1/profiles",
        headers=household["headers"],
        json={"display_name": "Appa", "profile_type": "adult", "timezone": "UTC"},
    )
    assert other.status_code == 201, other.text
    imported = client.post(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json=_r4_import_bundle(
            household["medication"]["exact_wording"],
            subject_id=other.json()["id"],
            subject_name=other.json()["display_name"],
        ),
    )
    assert imported.status_code == 201, imported.text

    reviewed = client.post(
        f"/api/v1/interoperability/fhir/imports/{imported.json()['id']}/review",
        headers=household["headers"],
        json={
            "request_index": 0,
            "subject_profile_id": household["profile"]["id"],
            "subject_confirmed": True,
            "medication_exact_wording": household["medication"]["exact_wording"],
            "instructions_as_written": "Take one tablet at 08:00",
            "dose_quantity": "1",
            "dose_unit": "tablet",
        },
    )

    assert reviewed.status_code == 409, reviewed.text
    assert "different DoseHearth profile" in reviewed.json()["detail"]
    assert imported.json()["proposed_fields"]["requests"][0]["source_subject"] == {
        "reference": f"urn:uuid:{other.json()['id']}",
        "display": other.json()["display_name"],
        "identifier": None,
        "resource_type": "Patient",
        "resource_id": other.json()["id"],
    }


def test_fhir_import_is_encrypted_review_only_and_cannot_change_the_reviewed_dose(
    client: TestClient,
    household: dict,
) -> None:
    imported = client.post(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json=_r4_import_bundle(household["medication"]["exact_wording"]),
    )
    assert imported.status_code == 201, imported.text
    item = imported.json()
    assert item["status"] == "needs_review"
    assert item["proposed_fields"]["requests"][0]["dose_quantity"] == "1"
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []

    with db.session_scope() as session:
        raw = session.execute(
            text("SELECT source_payload FROM interop_imports WHERE id = :id"),
            {"id": item["id"].replace("-", "")},
        ).scalar_one()
    assert raw.startswith("dh1:")
    assert household["medication"]["exact_wording"] not in raw

    reviewed = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/review",
        headers=household["headers"],
        json={
            "request_index": 0,
            "subject_profile_id": household["profile"]["id"],
            "subject_confirmed": True,
            "medication_exact_wording": household["medication"]["exact_wording"],
            "instructions_as_written": "Take one tablet at 08:00",
            "dose_quantity": "1",
            "dose_unit": "tablet",
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["status"] == "reviewed"

    regimen = {
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "instructions_as_written": "Take one tablet at 08:00",
        "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
        "home_timezone": "Asia/Kolkata",
        "dose_quantity": "2",
        "dose_unit": "tablet",
        "start_at": datetime.now(UTC).isoformat(),
    }
    mismatch = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={"regimen": regimen},
    )
    assert mismatch.status_code == 409
    assert "prescribed quantity" in mismatch.json()["detail"]
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []

    activated = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={"regimen": {**regimen, "dose_quantity": "1"}},
    )
    assert activated.status_code == 201, activated.text
    imports = client.get(
        "/api/v1/interoperability/fhir/imports", headers=household["headers"]
    ).json()
    assert imports[0]["status"] == "activated"
    replay = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={"regimen": {**regimen, "dose_quantity": "1"}},
    )
    assert replay.status_code == 409


def test_deleting_an_activated_fhir_import_does_not_relabel_it_rejected(
    client: TestClient,
    household: dict,
) -> None:
    """Once an import has activated -- creating and governing a regimen --
    deleting it must not flip its status to "rejected". That would leave
    the import queue and audit trail claiming the source was rejected
    while the regimen it produced is still active, a state that misleads
    anyone reviewing why a regimen exists."""

    imported = client.post(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json=_r4_import_bundle(household["medication"]["exact_wording"]),
    )
    assert imported.status_code == 201, imported.text
    item = imported.json()

    reviewed = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/review",
        headers=household["headers"],
        json={
            "request_index": 0,
            "subject_profile_id": household["profile"]["id"],
            "subject_confirmed": True,
            "medication_exact_wording": household["medication"]["exact_wording"],
            "instructions_as_written": "Take one tablet at 08:00",
            "dose_quantity": "1",
            "dose_unit": "tablet",
        },
    )
    assert reviewed.status_code == 200, reviewed.text

    regimen = {
        "profile_id": household["profile"]["id"],
        "medication_id": household["medication"]["id"],
        "instructions_as_written": "Take one tablet at 08:00",
        "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
        "home_timezone": "Asia/Kolkata",
        "dose_quantity": "1",
        "dose_unit": "tablet",
        "start_at": datetime.now(UTC).isoformat(),
    }
    activated = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={"regimen": regimen},
    )
    assert activated.status_code == 201, activated.text

    deleted = client.delete(
        f"/api/v1/interoperability/fhir/imports/{item['id']}",
        headers=household["headers"],
    )
    assert deleted.status_code == 409
    assert "activated" in deleted.json()["detail"]

    imports = client.get(
        "/api/v1/interoperability/fhir/imports", headers=household["headers"]
    ).json()
    assert next(row for row in imports if row["id"] == item["id"])["status"] == "activated"
    assert client.get("/api/v1/regimens", headers=household["headers"]).json()[0]["status"] == (
        "active"
    )


def test_fhir_activation_rejects_an_extra_unreviewed_dose_variant(
    client: TestClient,
    household: dict,
) -> None:
    """Only dose_variants[0] was checked against the reviewed FHIR dose, so a
    second, unreviewed variant could previously ride along on activation and
    be referenced by a schedule rule -- administering a dose that never
    crossed FHIR human review.
    """

    imported = client.post(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json=_r4_import_bundle(household["medication"]["exact_wording"]),
    )
    assert imported.status_code == 201, imported.text
    item = imported.json()

    reviewed = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/review",
        headers=household["headers"],
        json={
            "request_index": 0,
            "subject_profile_id": household["profile"]["id"],
            "subject_confirmed": True,
            "medication_exact_wording": household["medication"]["exact_wording"],
            "instructions_as_written": "Take one tablet at 08:00",
            "dose_quantity": "1",
            "dose_unit": "tablet",
        },
    )
    assert reviewed.status_code == 200, reviewed.text

    variant_id = "11111111-1111-1111-1111-111111111111"
    extra_variant_id = "22222222-2222-2222-2222-222222222222"
    extra_variant = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={
            "regimen": {
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "instructions_as_written": "Take one tablet at 08:00",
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
                        },
                        {
                            "variant_id": extra_variant_id,
                            "label": "Unreviewed extra dose",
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
    assert "exactly the one dose variant" in extra_variant.json()["detail"]
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []


def test_fhir_import_rejects_unbounded_or_non_medication_bundles(
    client: TestClient,
    household: dict,
) -> None:
    response = client.post(
        f"/api/v1/interoperability/fhir/R5/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json={
            "resourceType": "Bundle",
            "entry": [{"resource": {"resourceType": "Observation", "id": "one"}}],
        },
    )
    assert response.status_code == 422
    assert "no MedicationRequest" in response.json()["detail"]


def _set_regimen(regimen: dict, **fields: object) -> None:
    """Write regimen columns the API deliberately does not expose.

    A course reaching its end_at is something time does, not something a
    request does, so there is no endpoint that puts a regimen in that state.
    """

    with db.session_scope() as session:
        row = session.get(Regimen, UUID(regimen["id"]))
        assert row is not None
        for name, value in fields.items():
            setattr(row, name, value)


def _exported_request_status(client: TestClient, household: dict) -> str:
    bundle = client.get(
        f"/api/v1/interoperability/fhir/R5/profiles/"
        f"{household['profile']['id']}/export",
        headers=household["headers"],
    ).json()
    return _resources(bundle)["MedicationRequest"][0]["status"]


def test_fhir_export_reports_a_finished_course_as_completed_not_active(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    """A finite course that has run past its end_at is not an active order.

    Nothing sweeps `Regimen.status` when a course simply runs out, so the row
    still reads "active" long after the last dose. Exporting that as FHIR
    `active` tells the receiving system to keep scheduling doses for a
    prescription that finished. FHIR separates the two endings, so a course
    that ran its planned length is `completed` while one ended early stays
    `stopped`.
    """

    assert _exported_request_status(client, household) == "active"

    _set_regimen(fixed_regimen, end_at=datetime.now(UTC) - timedelta(days=1))

    assert _exported_request_status(client, household) == "completed"


def test_fhir_export_still_reports_a_regimen_stopped_early_as_stopped(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    """The completed/stopped distinction must not collapse: a course ended by
    hand is `stopped` whether or not an end_at has also passed."""

    _set_regimen(
        fixed_regimen,
        status="stopped",
        end_at=datetime.now(UTC) - timedelta(days=1),
    )

    assert _exported_request_status(client, household) == "stopped"


def test_fhir_export_keeps_a_course_active_until_its_end_passes(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    """A finite course still running is active; the boundary is end_at, not
    the mere presence of one."""

    _set_regimen(fixed_regimen, end_at=datetime.now(UTC) + timedelta(days=30))

    assert _exported_request_status(client, household) == "active"


def test_a_rejected_fhir_import_cannot_be_reviewed_back_into_life(
    client: TestClient,
    household: dict,
) -> None:
    """Rejection is terminal. A review arriving afterwards must not write
    "reviewed" over it, because a reviewed import can then be activated --
    turning a source a manager explicitly refused into a live regimen."""

    imported = client.post(
        f"/api/v1/interoperability/fhir/R4/profiles/{household['profile']['id']}/imports",
        headers=household["headers"],
        json=_r4_import_bundle(household["medication"]["exact_wording"]),
    )
    assert imported.status_code == 201, imported.text
    item = imported.json()

    rejected = client.delete(
        f"/api/v1/interoperability/fhir/imports/{item['id']}",
        headers=household["headers"],
    )
    assert rejected.status_code == 204, rejected.text

    late_review = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/review",
        headers=household["headers"],
        json={
            "request_index": 0,
            "subject_profile_id": household["profile"]["id"],
            "subject_confirmed": True,
            "medication_exact_wording": household["medication"]["exact_wording"],
            "instructions_as_written": "Take one tablet at 08:00",
            "dose_quantity": "1",
            "dose_unit": "tablet",
        },
    )
    assert late_review.status_code == 409, late_review.text

    imports = client.get(
        "/api/v1/interoperability/fhir/imports", headers=household["headers"]
    ).json()
    assert next(row for row in imports if row["id"] == item["id"])["status"] == "rejected"

    # And it stays unactivatable.
    activated = client.post(
        f"/api/v1/interoperability/fhir/imports/{item['id']}/activate",
        headers=household["headers"],
        json={
            "regimen": {
                "profile_id": household["profile"]["id"],
                "medication_id": household["medication"]["id"],
                "instructions_as_written": "Take one tablet at 08:00",
                "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
                "home_timezone": "Asia/Kolkata",
                "dose_quantity": "1",
                "dose_unit": "tablet",
                "start_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    assert activated.status_code == 409, activated.text
    assert client.get("/api/v1/regimens", headers=household["headers"]).json() == []
