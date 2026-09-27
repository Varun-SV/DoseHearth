"""Versioned FHIR R4/R5 exchange with an explicit human-review boundary."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import require_profile_capability
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import (
    DoseEvent,
    InteropImport,
    Medication,
    OccurrenceState,
    Profile,
    Regimen,
)
from dosehearth.routers.regimens import create_regimen_record
from dosehearth.schemas import RegimenCreate, RegimenResponse
from dosehearth.services import parse_schedule_plan, record_audit

router = APIRouter(prefix="/api/v1/interoperability/fhir", tags=["FHIR interoperability"])

FHIRVersion = Literal["R4", "R5"]
MAX_BUNDLE_ENTRIES = 500
MAX_BUNDLE_BYTES = 5 * 1024 * 1024
SCHEDULE_EXTENSION = "https://dosehearth.local/fhir/StructureDefinition/schedule-v2"
PROFILE_TYPE_EXTENSION = "https://dosehearth.local/fhir/StructureDefinition/profile-type"


class FhirImportResponse(BaseModel):
    id: UUID
    profile_id: UUID
    adapter: str
    status: str
    proposed_fields: dict[str, Any]
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class FhirImportReview(BaseModel):
    request_index: int = Field(ge=0, le=MAX_BUNDLE_ENTRIES - 1)
    subject_profile_id: UUID
    subject_confirmed: Literal[True]
    medication_exact_wording: str = Field(min_length=1, max_length=500)
    instructions_as_written: str | None = Field(default=None, max_length=10_000)
    dose_quantity: Decimal | None = Field(default=None, gt=0)
    dose_unit: str | None = Field(default=None, min_length=1, max_length=64)


class FhirImportActivation(BaseModel):
    regimen: RegimenCreate


def _import_response(item: InteropImport) -> FhirImportResponse:
    return FhirImportResponse.model_validate(item, from_attributes=True)


def _fhir_number(value: Decimal) -> int | float:
    integral = value.to_integral_value()
    return int(integral) if value == integral else float(value)


def _concept_text(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    text = value.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()
    coding = value.get("coding")
    if isinstance(coding, list):
        for item in coding:
            if not isinstance(item, dict):
                continue
            display = item.get("display")
            code = item.get("code")
            if isinstance(display, str) and display.strip():
                return display.strip()
            if isinstance(code, str) and code.strip():
                return code.strip()
    return None


def _reference(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    reference = value.get("reference")
    return reference if isinstance(reference, str) else None


def _resource_index(entries: list[Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("resource"), dict):
            continue
        resource = entry["resource"]
        resource_type = resource.get("resourceType")
        resource_id = resource.get("id")
        if isinstance(resource_type, str) and isinstance(resource_id, str):
            result[f"{resource_type}/{resource_id}"] = resource
        full_url = entry.get("fullUrl")
        if isinstance(full_url, str):
            result[full_url] = resource
    return result


def _patient_display(resource: dict[str, Any]) -> str | None:
    names = resource.get("name")
    if not isinstance(names, list):
        return None
    for name in names:
        if not isinstance(name, dict):
            continue
        text = name.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
        given = name.get("given")
        family = name.get("family")
        parts = (
            [item.strip() for item in given if isinstance(item, str) and item.strip()]
            if isinstance(given, list)
            else []
        )
        if isinstance(family, str) and family.strip():
            parts.append(family.strip())
        if parts:
            return " ".join(parts)
    return None


def _subject_details(
    resource: dict[str, Any], resources: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    subject = resource.get("subject")
    if not isinstance(subject, dict):
        return None
    reference = subject.get("reference")
    display = subject.get("display")
    identifier = subject.get("identifier")
    target = resources.get(reference) if isinstance(reference, str) else None
    result: dict[str, Any] = {
        "reference": (
            reference.strip() if isinstance(reference, str) and reference.strip() else None
        ),
        "display": display.strip() if isinstance(display, str) and display.strip() else None,
        "identifier": (
            {
                "system": identifier.get("system"),
                "value": identifier.get("value"),
            }
            if isinstance(identifier, dict)
            and isinstance(identifier.get("value"), str)
            and identifier["value"].strip()
            else None
        ),
    }
    if isinstance(target, dict):
        result["resource_type"] = target.get("resourceType")
        result["resource_id"] = target.get("id")
        result["display"] = result["display"] or _patient_display(target)
    if not any((result["reference"], result["display"], result["identifier"])):
        return None
    return result


def _local_subject_profile_id(
    session: Session, household_id: UUID, source_subject: dict[str, Any]
) -> UUID | None:
    candidates: list[str] = []
    reference = source_subject.get("reference")
    if isinstance(reference, str):
        normalized = reference.removeprefix("urn:uuid:").removeprefix("Patient/")
        if "/Patient/" in normalized:
            normalized = normalized.rsplit("/", 1)[-1]
        candidates.append(normalized)
    resource_id = source_subject.get("resource_id")
    if isinstance(resource_id, str):
        candidates.append(resource_id)
    for candidate in candidates:
        try:
            profile_id = UUID(candidate)
        except (TypeError, ValueError):
            continue
        profile = session.scalar(
            select(Profile).where(
                Profile.id == profile_id,
                Profile.household_id == household_id,
            )
        )
        if profile is not None:
            return profile.id
    return None


def _medication_text(
    resource: dict[str, Any],
    version: FHIRVersion,
    resources: dict[str, dict[str, Any]],
) -> str | None:
    if version == "R4":
        direct = _concept_text(resource.get("medicationCodeableConcept"))
        reference = _reference(resource.get("medicationReference"))
    else:
        medication = resource.get("medication")
        direct = _concept_text(medication.get("concept")) if isinstance(medication, dict) else None
        reference = (
            _reference(medication.get("reference")) if isinstance(medication, dict) else None
        )
    if direct:
        return direct
    target = resources.get(reference or "")
    return _concept_text(target.get("code")) if target else None


def _dose_details(resource: dict[str, Any]) -> tuple[str | None, Decimal | None, str | None]:
    dosage = resource.get("dosageInstruction") or resource.get("dosage") or []
    if isinstance(dosage, dict):
        dosage = [dosage]
    if not isinstance(dosage, list) or not dosage:
        return None, None, None
    first = dosage[0]
    if not isinstance(first, dict):
        return None, None, None
    instructions = first.get("text") if isinstance(first.get("text"), str) else None
    dose_and_rate = first.get("doseAndRate")
    quantity: Any = None
    if isinstance(dose_and_rate, list) and dose_and_rate:
        row = dose_and_rate[0]
        if isinstance(row, dict):
            quantity = row.get("doseQuantity")
    if quantity is None:
        quantity = first.get("doseQuantity") or first.get("dose")
    if not isinstance(quantity, dict):
        return instructions, None, None
    raw_value = quantity.get("value")
    unit = quantity.get("unit") or quantity.get("code")
    try:
        value = Decimal(str(raw_value)) if raw_value is not None else None
    except (InvalidOperation, TypeError, ValueError):
        value = None
    return instructions, value, unit if isinstance(unit, str) else None


def _extract_candidates(bundle: dict[str, Any], version: FHIRVersion) -> dict[str, Any]:
    if bundle.get("resourceType") != "Bundle":
        raise HTTPException(status_code=422, detail="FHIR import must be a Bundle resource")
    entries = bundle.get("entry", [])
    if not isinstance(entries, list):
        raise HTTPException(status_code=422, detail="FHIR Bundle.entry must be an array")
    if len(entries) > MAX_BUNDLE_ENTRIES:
        raise HTTPException(status_code=413, detail="FHIR Bundle has too many entries")
    resources = _resource_index(entries)
    candidates: list[dict[str, Any]] = []
    ignored: set[str] = set()
    for entry in entries:
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict):
            continue
        resource_type = resource.get("resourceType")
        if resource_type not in {"MedicationRequest", "MedicationStatement"}:
            if isinstance(resource_type, str) and resource_type not in {"Medication", "Patient"}:
                ignored.add(resource_type)
            continue
        medication = _medication_text(resource, version, resources)
        instructions, quantity, unit = _dose_details(resource)
        candidates.append(
            {
                "source_resource_type": resource_type,
                "source_resource_id": resource.get("id"),
                "medication_exact_wording": medication,
                "instructions_as_written": instructions,
                "dose_quantity": str(quantity) if quantity is not None else None,
                "dose_unit": unit,
                "status": resource.get("status"),
                "source_subject": _subject_details(resource, resources),
            }
        )
    if not candidates:
        raise HTTPException(
            status_code=422,
            detail="FHIR Bundle contains no MedicationRequest or MedicationStatement to review",
        )
    return {
        "fhir_version": version,
        "requests": candidates,
        "ignored_resource_types": sorted(ignored),
        "warnings": [
            "FHIR content is imported only as a review draft.",
            "FHIR timing is not activated automatically; a manager must build and preview the "
            "DoseHearth schedule explicitly.",
        ],
    }


def _medication_reference(version: FHIRVersion, medication_id: UUID) -> dict[str, Any]:
    reference = {"reference": f"urn:uuid:{medication_id}"}
    return (
        {"medicationReference": reference}
        if version == "R4"
        else {"medication": {"reference": reference}}
    )


def _medication_resource(medication: Medication) -> dict[str, Any]:
    result: dict[str, Any] = {
        "resourceType": "Medication",
        "id": str(medication.id),
        "code": {"text": medication.exact_wording},
    }
    if medication.dose_form:
        result["form"] = {"text": medication.dose_form}
    return result


def _request_status(regimen: Regimen, moment: datetime) -> str:
    """FHIR MedicationRequest.status for a DoseHearth regimen.

    A finite course whose end_at has passed is no longer an active order even
    though its row still reads "active": nothing sweeps that column when a
    course simply runs out. FHIR separates the two endings -- "stopped" is an
    order ended early, "completed" one that ran its planned course -- so a
    system importing this bundle does not keep scheduling doses for a
    prescription that finished on its own.
    """

    if regimen.status != "active":
        return "stopped"
    if regimen.end_at is not None and regimen.end_at <= moment:
        return "completed"
    return "active"


def _request_resource(
    regimen: Regimen, version: FHIRVersion, moment: datetime
) -> dict[str, Any]:
    schedule = json.dumps(regimen.schedule_rule, separators=(",", ":"), sort_keys=True)
    # regimen.dose_quantity/dose_unit hold the first dose variant's inventory
    # consumption (what RegimenCreate._normalize_schedule stores there for
    # legacy compatibility), not the prescribed dose -- read the prescribed
    # quantity from the schedule itself, as _administration_resource already
    # does, so a MedicationRequest reports the patient's actual prescription.
    plan = parse_schedule_plan(regimen.schedule_rule)
    default_variant = plan.dose_variants[0]
    request: dict[str, Any] = {
        "resourceType": "MedicationRequest",
        "id": str(regimen.id),
        "status": _request_status(regimen, moment),
        "intent": "order",
        "subject": {"reference": f"urn:uuid:{regimen.profile_id}"},
        "authoredOn": regimen.created_at.isoformat(),
        "dosageInstruction": [
            {
                "text": regimen.instructions_as_written or "Schedule recorded in DoseHearth",
                "doseAndRate": [
                    {
                        "doseQuantity": {
                            "value": _fhir_number(default_variant.prescribed_quantity),
                            "unit": default_variant.prescribed_unit,
                        }
                    }
                ],
            }
        ],
        "extension": [{"url": SCHEDULE_EXTENSION, "valueString": schedule}],
    }
    request.update(_medication_reference(version, regimen.medication_id))
    if version == "R5":
        request["renderedDosageInstruction"] = (
            regimen.instructions_as_written or "Schedule recorded in DoseHearth"
        )
        request["effectiveDosePeriod"] = {"start": regimen.start_at.isoformat()}
        if regimen.end_at:
            request["effectiveDosePeriod"]["end"] = regimen.end_at.isoformat()
    return request


def _administration_resource(
    state: OccurrenceState,
    event: DoseEvent,
    regimen: Regimen,
    version: FHIRVersion,
) -> dict[str, Any]:
    plan = parse_schedule_plan(regimen.schedule_rule)
    variant = next(
        (item for item in plan.dose_variants if item.variant_id == event.dose_variant_id),
        None,
    )
    quantity = variant.prescribed_quantity if variant else regimen.dose_quantity
    unit = variant.prescribed_unit if variant else regimen.dose_unit
    completed = state.action in {"taken", "vomited"}
    resource: dict[str, Any] = {
        "resourceType": "MedicationAdministration",
        "id": str(event.id),
        "status": "completed" if completed else "not-done",
        "subject": {"reference": f"urn:uuid:{state.profile_id}"},
        "request": {"reference": f"urn:uuid:{state.regimen_id}"},
        "recorded": event.recorded_at.isoformat(),
        "dosage": {
            "text": regimen.instructions_as_written or f"{quantity} {unit}",
            "dose": {"value": _fhir_number(quantity), "unit": unit},
        },
    }
    resource.update(_medication_reference(version, regimen.medication_id))
    time_key = "effectiveDateTime" if version == "R4" else "occurrenceDateTime"
    resource[time_key] = event.occurred_at.isoformat()
    if not completed:
        reason = f"DoseHearth resolution: {state.action}"
        resource["statusReason"] = [{"text": reason}]
    elif state.action == "vomited":
        resource["note"] = [{"text": "Recorded as vomited after administration"}]
    return resource


@router.get("/{version}/profiles/{profile_id}/export")
def export_fhir_bundle(
    version: FHIRVersion,
    profile_id: UUID,
    principal: CurrentPrincipal,
    include_dose_history: bool = True,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    profile = require_profile_capability(
        session,
        principal,
        profile_id,
        action="view_records",
        category="records",
    )
    # One instant for the whole bundle, so every MedicationRequest in it is
    # judged active or finished against the same moment.
    exported_at = datetime.now(UTC)
    regimens = list(
        session.scalars(
            select(Regimen).where(
                Regimen.household_id == principal.household_id,
                Regimen.profile_id == profile.id,
            )
        )
    )
    medication_ids = {item.medication_id for item in regimens}
    medications = list(
        session.scalars(
            select(Medication).where(
                Medication.household_id == principal.household_id,
                Medication.id.in_(medication_ids),
            )
        )
    )
    resources: list[dict[str, Any]] = [
        {
            "resourceType": "Patient",
            "id": str(profile.id),
            "active": profile.archived_at is None,
            "name": [{"text": profile.display_name}],
            "extension": [{"url": PROFILE_TYPE_EXTENSION, "valueCode": profile.profile_type}],
        },
        *[_medication_resource(item) for item in medications],
        *[_request_resource(item, version, exported_at) for item in regimens],
    ]
    if include_dose_history:
        states = list(
            session.scalars(
                select(OccurrenceState).where(
                    OccurrenceState.household_id == principal.household_id,
                    OccurrenceState.profile_id == profile.id,
                )
            )
        )
        events = {
            item.id: item
            for item in session.scalars(
                select(DoseEvent).where(
                    DoseEvent.household_id == principal.household_id,
                    DoseEvent.id.in_([state.current_event_id for state in states]),
                )
            )
        }
        regimen_map = {item.id: item for item in regimens}
        resources.extend(
            _administration_resource(
                state,
                events[state.current_event_id],
                regimen_map[state.regimen_id],
                version,
            )
            for state in states
            if state.current_event_id in events and state.regimen_id in regimen_map
        )
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "timestamp": datetime.now(UTC).isoformat(),
        "meta": {
            "tag": [
                {
                    "system": "https://dosehearth.local/fhir/version",
                    "code": version,
                }
            ]
        },
        "entry": [
            {
                "fullUrl": f"urn:uuid:{resource['id']}",
                "resource": resource,
            }
            for resource in resources
        ],
    }


@router.post(
    "/{version}/profiles/{profile_id}/imports",
    response_model=FhirImportResponse,
    status_code=status.HTTP_201_CREATED,
)
def import_fhir_bundle(
    version: FHIRVersion,
    profile_id: UUID,
    principal: RequireManager,
    payload: dict[str, Any] = Body(),
    session: Session = Depends(get_db),
) -> FhirImportResponse:
    profile = require_profile_capability(
        session,
        principal,
        profile_id,
        action="upload_documents",
        category="records",
    )
    serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    if len(serialized.encode("utf-8")) > MAX_BUNDLE_BYTES:
        raise HTTPException(status_code=413, detail="FHIR Bundle exceeds the 5 MiB limit")
    proposals = _extract_candidates(payload, version)
    item = InteropImport(
        household_id=principal.household_id,
        profile_id=profile.id,
        adapter=f"fhir-{version.lower()}",
        source_payload=serialized,
        proposed_fields=proposals,
        created_by=principal.account_id,
    )
    session.add(item)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "fhir.import_created",
        "interop_import",
        item.id,
        {"version": version, "profile_id": str(profile.id)},
    )
    return _import_response(item)


def _get_import(
    session: Session,
    household_id: UUID,
    import_id: UUID,
    *,
    for_update: bool = False,
) -> InteropImport:
    statement = select(InteropImport).where(
        InteropImport.id == import_id,
        InteropImport.household_id == household_id,
    )
    if for_update:
        # populate_existing matters as much as the lock: with_for_update()
        # locks the row in the database, but SQLAlchemy would still hand back
        # attribute values already cached in this session's identity map, so
        # a status read after the lock could be the pre-lock value.
        statement = statement.with_for_update().execution_options(populate_existing=True)
    item = session.scalar(statement)
    if item is None:
        raise HTTPException(status_code=404, detail="FHIR import not found")
    return item


@router.get("/imports", response_model=list[FhirImportResponse])
def list_fhir_imports(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[FhirImportResponse]:
    rows = session.scalars(
        select(InteropImport)
        .where(InteropImport.household_id == principal.household_id)
        .order_by(InteropImport.created_at.desc())
    )
    return [_import_response(item) for item in rows]


@router.post("/imports/{import_id}/review", response_model=FhirImportResponse)
def review_fhir_import(
    import_id: UUID,
    payload: FhirImportReview,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> FhirImportResponse:
    # Lock before reading the status, as activation and rejection do. This is
    # the third writer of that column, and leaving it unlocked kept the race
    # the other two closed: a review overlapping a rejection reads
    # "needs_review", passes the check below, and flushes "reviewed" over the
    # terminal state the rejection just committed -- making an import a
    # manager explicitly rejected activatable again.
    item = _get_import(session, principal.household_id, import_id, for_update=True)
    if item.status != "needs_review":
        raise HTTPException(status_code=409, detail="FHIR import has already been reviewed")
    requests = item.proposed_fields.get("requests")
    if not isinstance(requests, list) or payload.request_index >= len(requests):
        raise HTTPException(status_code=422, detail="request_index is outside this import")
    selected = requests[payload.request_index]
    if not isinstance(selected, dict):
        raise HTTPException(status_code=422, detail="selected FHIR request is invalid")
    source_subject = selected.get("source_subject")
    if not isinstance(source_subject, dict):
        raise HTTPException(
            status_code=422,
            detail="selected FHIR request has no verifiable subject",
        )
    if payload.subject_profile_id != item.profile_id:
        raise HTTPException(
            status_code=422,
            detail="reviewed subject profile does not match the FHIR import target",
        )
    local_subject_profile_id = _local_subject_profile_id(
        session, principal.household_id, source_subject
    )
    if local_subject_profile_id is not None and local_subject_profile_id != item.profile_id:
        raise HTTPException(
            status_code=409,
            detail="FHIR subject resolves to a different DoseHearth profile",
        )
    item.proposed_fields = {
        **item.proposed_fields,
        "reviewed": {
            "request_index": payload.request_index,
            "source": selected,
            "subject_profile_id": str(payload.subject_profile_id),
            "subject_confirmed": payload.subject_confirmed,
            "medication_exact_wording": payload.medication_exact_wording,
            "instructions_as_written": payload.instructions_as_written,
            "dose_quantity": (
                str(payload.dose_quantity) if payload.dose_quantity is not None else None
            ),
            "dose_unit": payload.dose_unit,
        },
    }
    item.status = "reviewed"
    item.reviewed_by = principal.account_id
    item.reviewed_at = datetime.now(UTC)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "fhir.import_reviewed",
        "interop_import",
        item.id,
        {
            "request_index": payload.request_index,
            "subject_profile_id": str(payload.subject_profile_id),
        },
    )
    return _import_response(item)


@router.post(
    "/imports/{import_id}/activate",
    response_model=RegimenResponse,
    status_code=status.HTTP_201_CREATED,
)
def activate_fhir_import(
    import_id: UUID,
    payload: FhirImportActivation,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RegimenResponse:
    # Lock the import row before reading its status: the regimen this
    # creates is not uniquely linked back to the import, so two concurrent
    # activations could both read "reviewed", both create a regimen, and
    # both commit -- leaving one reviewed source with two active schedules.
    # Holding the row lock across the check and the status write makes the
    # second request observe "activated" and fall into the 409 above.
    item = _get_import(session, principal.household_id, import_id, for_update=True)
    if item.status != "reviewed":
        raise HTTPException(status_code=409, detail="FHIR import must be reviewed first")
    if payload.regimen.profile_id != item.profile_id:
        raise HTTPException(status_code=422, detail="regimen profile does not match FHIR import")
    reviewed = item.proposed_fields.get("reviewed")
    if not isinstance(reviewed, dict):
        raise HTTPException(status_code=409, detail="FHIR review projection is missing")
    if (
        reviewed.get("subject_profile_id") != str(item.profile_id)
        or reviewed.get("subject_confirmed") is not True
    ):
        raise HTTPException(status_code=409, detail="FHIR subject review is missing")
    medication = session.scalar(
        select(Medication).where(
            Medication.id == payload.regimen.medication_id,
            Medication.household_id == principal.household_id,
        )
    )
    if medication is None:
        raise HTTPException(status_code=404, detail="medication not found")
    if (
        medication.exact_wording.strip()
        != str(reviewed.get("medication_exact_wording", "")).strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="selected medication wording does not match the reviewed FHIR wording",
        )
    assert payload.regimen.schedule is not None
    prescribed_variant = payload.regimen.schedule.dose_variants[0]
    reviewed_quantity = reviewed.get("dose_quantity")
    reviewed_unit = reviewed.get("dose_unit")
    if reviewed_quantity is not None:
        try:
            expected_quantity = Decimal(str(reviewed_quantity))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="reviewed FHIR dose is invalid") from exc
        if expected_quantity != prescribed_variant.prescribed_quantity:
            raise HTTPException(
                status_code=409,
                detail="regimen prescribed quantity does not match the reviewed FHIR dose",
            )
    if isinstance(reviewed_unit, str) and (
        prescribed_variant.prescribed_unit.strip() != reviewed_unit.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="regimen prescribed unit does not match the reviewed FHIR dose",
        )
    if len(payload.regimen.schedule.dose_variants) != 1:
        raise HTTPException(
            status_code=409,
            detail="regimen must have exactly the one dose variant that was reviewed",
        )
    reviewed_instructions = reviewed.get("instructions_as_written")
    if (
        isinstance(reviewed_instructions, str)
        and (payload.regimen.instructions_as_written or "").strip() != reviewed_instructions.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="regimen instructions do not match the reviewed FHIR instructions",
        )
    response = create_regimen_record(payload.regimen, principal, session)
    item.status = "activated"
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "fhir.import_activated",
        "interop_import",
        item.id,
        {"regimen_id": str(response.id)},
    )
    return response


@router.delete("/imports/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def reject_fhir_import(
    import_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    # Lock before reading the status. Without it a reject that overlaps an
    # activation reads "reviewed", passes the terminal check below, and
    # overwrites the status the activation just wrote -- leaving an import
    # marked rejected even though it already created a regimen.
    item = _get_import(session, principal.household_id, import_id, for_update=True)
    if item.status in ("activated", "rejected"):
        raise HTTPException(
            status_code=409,
            detail=(
                "this import was already "
                f"{item.status}; a terminal import cannot be rejected"
            ),
        )
    item.status = "rejected"
    item.reviewed_by = principal.account_id
    item.reviewed_at = datetime.now(UTC)
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "fhir.import_rejected",
        "interop_import",
        item.id,
    )
