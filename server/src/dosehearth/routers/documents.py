"""Encrypted document capture, local extraction, and mandatory human review."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import quote, unquote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
)
from dosehearth.auth import CurrentPrincipal, RequireCaregiver, RequireManager
from dosehearth.db import get_db
from dosehearth.document_extraction import (
    ExtractionError,
    OcrResult,
    data_url,
    run_local_ocr,
    structured_field_proposals,
)
from dosehearth.document_store import (
    DocumentStorageError,
    delete_document,
    maximum_document_bytes,
    read_document,
    store_document,
    validate_upload,
)
from dosehearth.models import (
    AiSettings,
    Document,
    ExtractedField,
    Medication,
    OcrRun,
    PrescriptionVersion,
    Profile,
)
from dosehearth.routers.household import lock_profile
from dosehearth.routers.regimens import create_regimen_record
from dosehearth.schemas import RegimenCreate, RegimenResponse, ScheduleRule
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["documents"])

DocumentType = Literal[
    "prescription",
    "packaging_label",
    "discharge_instruction",
    "lab_report",
    "general_record",
    "other",
]
ReviewStatus = Literal["confirmed", "corrected", "rejected"]
REQUIRED_PRESCRIPTION_FIELDS = frozenset(
    {"subject", "medication_exact_wording", "dose_quantity", "dose_unit", "schedule"}
)
_APPROVED_SCHEDULE_RULE_ADAPTER: TypeAdapter[Any] = TypeAdapter(ScheduleRule)


def _rule_shape(rule: Any) -> dict[str, Any]:
    """A V2 rule's dict form with its randomly-generated identifiers
    stripped, so two independently-constructed rules with the same
    schedule can be compared for equality."""

    # Compare typed Decimal values so 246 and 246.0 are equal. No rounding
    # or tolerance may allow a different interval through approval.
    return rule.model_dump(mode="python", exclude={"rule_id", "dose_variant_id"})


class DocumentResponse(BaseModel):
    id: UUID
    profile_id: UUID
    document_type: str
    status: str
    original_filename: str
    media_type: str
    locale: str | None
    sha256: str
    size_bytes: int
    created_at: datetime


class OcrRunResponse(BaseModel):
    id: UUID
    document_id: UUID
    engine: str
    engine_version: str
    model_id: str | None
    locale: str | None
    status: str
    error_code: str | None
    error_detail: str | None
    started_at: datetime | None
    completed_at: datetime | None


class ExtractedFieldResponse(BaseModel):
    id: UUID
    document_id: UUID
    ocr_run_id: UUID
    field_key: str
    raw_text: str
    candidate: Any
    page_number: int
    bounding_box: dict[str, Any] | None
    confidence: Decimal | None
    model_id: str | None
    model_version: str | None
    warnings: list[str]
    review_status: str
    reviewed_value: Any | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None


class ManualFieldCreate(BaseModel):
    field_key: str = Field(min_length=1, max_length=120)
    raw_text: str = Field(min_length=1, max_length=20_000)
    candidate: Any
    page_number: int = Field(default=1, ge=1, le=10_000)
    bounding_box: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list, max_length=20)


class FieldReview(BaseModel):
    decision: ReviewStatus
    reviewed_value: Any | None = None


class ExtractionRequest(BaseModel):
    use_structured_model: bool = True
    locale: str | None = Field(default=None, max_length=32)
    model_task: Literal["ocr", "vision", "text"] | None = None
    settings_updated_at: AwareDatetime | None = None
    source_field_id: UUID | None = None


class PrescriptionVersionResponse(BaseModel):
    id: UUID
    profile_id: UUID
    document_id: UUID
    version_number: int
    status: str
    source_sha256: str
    reviewed_fields: dict[str, Any]
    approved_by: UUID | None
    approved_at: datetime | None
    activated_at: datetime | None
    created_at: datetime


class PrescriptionActivation(BaseModel):
    regimen: RegimenCreate


def _document_response(item: Document) -> DocumentResponse:
    return DocumentResponse.model_validate(item, from_attributes=True)


def _run_response(item: OcrRun) -> OcrRunResponse:
    return OcrRunResponse.model_validate(item, from_attributes=True)


def _field_response(item: ExtractedField) -> ExtractedFieldResponse:
    return ExtractedFieldResponse.model_validate(item, from_attributes=True)


def _prescription_response(item: PrescriptionVersion) -> PrescriptionVersionResponse:
    return PrescriptionVersionResponse.model_validate(item, from_attributes=True)


def _get_document(
    session: Session,
    principal: CurrentPrincipal,
    document_id: UUID,
) -> Document:
    item = session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.household_id == principal.household_id,
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="document not found")
    require_profile_capability(
        session,
        principal,
        item.profile_id,
        action="view_documents",
        category="documents",
    )
    return item


@router.get("/documents", response_model=list[DocumentResponse])
def list_documents(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> list[DocumentResponse]:
    statement = select(Document).where(Document.household_id == principal.household_id)
    if profile_id is not None:
        require_profile_capability(
            session,
            principal,
            profile_id,
            action="view_documents",
            category="documents",
        )
        statement = statement.where(Document.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_documents", category="documents"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(Document.profile_id.in_(scope))
    return [
        _document_response(item)
        for item in session.scalars(statement.order_by(Document.created_at.desc()))
    ]


@router.post(
    "/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    request: Request,
    principal: CurrentPrincipal,
    profile_id: UUID = Query(...),
    document_type: DocumentType = Query(...),
    locale: str | None = Query(default=None, max_length=32),
    session: Session = Depends(get_db),
) -> DocumentResponse:
    require_profile_capability(
        session,
        principal,
        profile_id,
        action="upload_documents",
        category="documents",
    )
    media_type = request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    encoded = request.headers.get("X-DoseHearth-Filename-UTF8")
    filename = (
        unquote(encoded) if encoded else request.headers.get("X-DoseHearth-Filename", "document")
    ).strip()
    filename = "".join(char for char in filename if char.isprintable())
    filename = filename.replace("\x00", "").replace("/", "_").replace("\\", "_")[:255]
    if not filename:
        filename = "document"
    maximum_bytes = maximum_document_bytes()
    declared_length = request.headers.get("Content-Length", "").strip()
    if declared_length:
        try:
            parsed_length = int(declared_length)
            if parsed_length < 0:
                raise ValueError
            if parsed_length > maximum_bytes:
                raise HTTPException(status_code=413, detail="document exceeds the upload limit")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid Content-Length header") from exc
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > maximum_bytes:
            raise HTTPException(status_code=413, detail="document exceeds the upload limit")
        chunks.extend(chunk)
    data = bytes(chunks)
    try:
        validate_upload(data, media_type)
    except DocumentStorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    digest = hashlib.sha256(data).hexdigest()
    # Deduplicate within the profile the document is being filed under, not
    # across the whole household. A Document carries exactly one profile_id
    # and there is no way to re-file or share one afterwards, so a
    # household-wide digest match permanently blocked two legitimate cases:
    # the same source page applying to two people (a prescription covering
    # siblings, one scanned insurance letter), and re-uploading against the
    # right profile after a manager first filed it under the wrong one.
    # Each copy is stored as its own encrypted blob, which it has to be:
    # store_document() keys the ciphertext by document_id and binds that id
    # into the AES-GCM associated data, so two documents cannot share a file.
    existing = session.scalar(
        select(Document.id).where(
            Document.household_id == principal.household_id,
            Document.profile_id == profile_id,
            Document.sha256 == digest,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail="this exact document is already stored for this profile",
        )

    document_id = uuid4()
    relative_key = ""
    try:
        relative_key = store_document(principal.household_id, document_id, data, digest=digest)
        item = Document(
            id=document_id,
            household_id=principal.household_id,
            profile_id=profile_id,
            document_type=document_type,
            original_filename=filename,
            media_type=media_type,
            locale=locale,
            sha256=digest,
            storage_key=relative_key,
            size_bytes=len(data),
            created_by=principal.account_id,
        )
        session.add(item)
        session.flush()
    except IntegrityError as exc:
        if relative_key:
            delete_document(relative_key)
        raise HTTPException(
            status_code=409, detail="this exact document is already stored"
        ) from exc
    except Exception:
        if relative_key:
            delete_document(relative_key)
        raise
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "document.uploaded",
        "document",
        item.id,
        {
            "profile_id": str(profile_id),
            "document_type": document_type,
            "media_type": media_type,
            "sha256": digest,
            "size_bytes": len(data),
        },
    )
    return _document_response(item)


@router.get("/documents/{document_id}/content")
def download_document(
    document_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> Response:
    item = _get_document(session, principal, document_id)
    try:
        data = read_document(
            principal.household_id,
            item.id,
            digest=item.sha256,
            relative_key=item.storage_key,
        )
    except DocumentStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    encoded = quote(item.original_filename, safe="")
    return Response(
        content=data,
        media_type=item.media_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{encoded}",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
            "Content-Digest": (
                "sha-256=:" + base64.b64encode(bytes.fromhex(item.sha256)).decode("ascii") + ":"
            ),
        },
    )


def _source_text(session: Session, item: Document, field_id: UUID) -> OcrResult:
    field = session.scalar(
        select(ExtractedField).where(
            ExtractedField.id == field_id,
            ExtractedField.document_id == item.id,
            ExtractedField.household_id == item.household_id,
            ExtractedField.field_key == "document_text",
            ExtractedField.review_status != "rejected",
        )
    )
    if field is None:
        raise HTTPException(422, "select an available text proposal from this document")
    value = field.reviewed_value if field.review_status == "corrected" else field.candidate
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(422, "the selected proposal has no text")
    return OcrResult("document_text", "1", value[:200_000], ())


def _model_for_scan(payload: ExtractionRequest, settings: AiSettings | None) -> str | None:
    # Legacy requests may use OCR text only. Never send image bytes implicitly.
    if not payload.model_task:
        if settings and settings.base_url and payload.use_structured_model:
            return settings.text_model or settings.vision_model
        return None
    if not payload.use_structured_model:
        raise HTTPException(422, "select either local OCR alone or one model")
    if not settings or not settings.base_url or settings.updated_at != payload.settings_updated_at:
        raise HTTPException(409, "AI settings changed. Refresh and check the destination again.")
    model = {
        "vision": settings.vision_model,
        "ocr": settings.ocr_model,
        "text": settings.text_model,
    }[payload.model_task]
    if not model:
        raise HTTPException(409, "assign a model for this task in AI settings first")
    return model


def _extract_proposals(
    item: Document,
    run: OcrRun,
    data: bytes,
    settings: AiSettings | None,
    task: str | None,
    ocr: OcrResult | None,
) -> list[dict[str, Any]]:
    image_input = task in {"vision", "ocr"}
    if image_input:
        run.engine = f"local_{task}_model"
        run.engine_version = "openai_compatible"
    elif ocr is None:
        ocr = run_local_ocr(data, item.media_type, run.locale)

    proposals: list[dict[str, Any]] = []
    if run.model_id and settings and settings.base_url:
        try:
            if ocr and not ocr.text.strip():
                raise ExtractionError("no_text", "No text detected. Try manual entry.")
            proposals = structured_field_proposals(
                base_url=settings.base_url,
                api_key=settings.api_key,
                model_id=run.model_id,
                source_text=ocr.text if ocr else "",
                image=data_url(data, item.media_type) if image_input else None,
                transcription=task == "ocr",
                timeout_seconds=settings.request_timeout_seconds,
            )
            if not proposals:
                raise ExtractionError("model_no_fields", "The model returned no usable fields.")
        except ExtractionError as exc:
            if ocr is None:
                try:
                    ocr = run_local_ocr(data, item.media_type, run.locale)
                except ExtractionError as fallback:
                    raise ExtractionError(
                        exc.code, f"{exc} Local OCR also failed. {fallback}"
                    ) from exc
            if not ocr.text.strip():
                raise
            run.error_code = exc.code
            run.error_detail = str(exc)[:1000]

    if ocr:
        run.engine = ocr.engine
        run.engine_version = ocr.engine_version
        run.raw_text = ocr.text
        run.provenance["regions"] = [
            {
                "page_number": region.page_number,
                "text": region.text,
                "bounding_box": region.bounding_box,
                "confidence": region.confidence,
            }
            for region in ocr.regions
        ]
        if not proposals:
            if not ocr.text.strip():
                raise ExtractionError("no_text", "No text detected. Try manual entry.")
            warnings = ["Check the original and review each required field manually."]
            if run.error_detail:
                warnings.insert(0, run.error_detail)
            proposals = [
                {
                    "field_key": "document_text",
                    "raw_text": ocr.text[:20_000],
                    "candidate": ocr.text[:200_000],
                    "warnings": warnings,
                }
            ]
    return proposals


@router.post("/documents/{document_id}/extract", response_model=OcrRunResponse)
def extract_document(
    document_id: UUID,
    payload: ExtractionRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> OcrRunResponse:
    item = _get_document(session, principal, document_id)
    if payload.model_task in {"ocr", "vision"} and item.media_type not in {
        "image/jpeg",
        "image/png",
    }:
        raise HTTPException(422, "direct image models require a JPEG or PNG")
    if payload.source_field_id and payload.model_task != "text":
        raise HTTPException(422, "a text proposal requires the text model")
    settings = (
        session.get(AiSettings, principal.household_id) if payload.use_structured_model else None
    )
    model_id = _model_for_scan(payload, settings)
    ocr = _source_text(session, item, payload.source_field_id) if payload.source_field_id else None
    run = OcrRun(
        household_id=principal.household_id,
        document_id=item.id,
        engine="local_ocr",
        engine_version="unknown",
        locale=payload.locale or item.locale,
        status="running",
        model_id=model_id,
        started_at=datetime.now(UTC),
        provenance={
            "source_sha256": item.sha256,
            "model_task": payload.model_task,
            "source_field_id": str(payload.source_field_id) if payload.source_field_id else None,
        },
    )
    # Don't hold SQLite's writer lock across a potentially slow OCR or model call.
    try:
        data = read_document(
            principal.household_id,
            item.id,
            digest=item.sha256,
            relative_key=item.storage_key,
        )
        proposals = _extract_proposals(item, run, data, settings, payload.model_task, ocr)
        session.add(run)
        session.flush()
        for proposal in proposals:
            confidence = _confidence(proposal.get("confidence"))
            session.add(
                ExtractedField(
                    household_id=principal.household_id,
                    document_id=item.id,
                    ocr_run_id=run.id,
                    field_key=proposal["field_key"],
                    raw_text=proposal["raw_text"],
                    candidate=proposal.get("candidate"),
                    page_number=proposal.get("page_number", 1),
                    bounding_box=proposal.get("bounding_box"),
                    confidence=confidence,
                    model_id=None if run.error_code else model_id,
                    model_version=None,
                    warnings=proposal.get("warnings", []),
                )
            )
        run.status = "succeeded"
        run.completed_at = datetime.now(UTC)
        item.status = "needs_review"
    except (DocumentStorageError, ExtractionError) as exc:
        session.add(run)
        run.status = "failed"
        run.error_code = getattr(exc, "code", "storage_error")
        run.error_detail = str(exc)[:1000]
        run.completed_at = datetime.now(UTC)
        item.status = "failed"
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "document.extraction_completed",
        "document",
        item.id,
        {
            "ocr_run_id": str(run.id),
            "status": run.status,
            "engine": run.engine,
            "model_id": run.model_id,
            "error_code": run.error_code,
        },
    )
    return _run_response(run)


def _confidence(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        candidate = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not candidate.is_finite() or not Decimal(0) <= candidate <= Decimal(1):
        return None
    return candidate.quantize(Decimal("0.000001"))


@router.get("/documents/{document_id}/fields", response_model=list[ExtractedFieldResponse])
def list_document_fields(
    document_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> list[ExtractedFieldResponse]:
    item = _get_document(session, principal, document_id)
    fields = session.scalars(
        select(ExtractedField)
        .where(
            ExtractedField.household_id == principal.household_id,
            ExtractedField.document_id == item.id,
        )
        .order_by(ExtractedField.created_at, ExtractedField.id)
    )
    return [_field_response(field) for field in fields]


@router.post(
    "/documents/{document_id}/fields",
    response_model=ExtractedFieldResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_manual_field(
    document_id: UUID,
    payload: ManualFieldCreate,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> ExtractedFieldResponse:
    item = _get_document(session, principal, document_id)
    require_profile_capability(
        session,
        principal,
        item.profile_id,
        action="upload_documents",
        category="documents",
    )
    run = session.scalar(
        select(OcrRun)
        .where(
            OcrRun.household_id == principal.household_id,
            OcrRun.document_id == item.id,
        )
        .order_by(OcrRun.created_at.desc())
    )
    if run is None:
        run = OcrRun(
            household_id=principal.household_id,
            document_id=item.id,
            engine="manual",
            engine_version="1",
            locale=item.locale,
            status="succeeded",
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            provenance={"source_sha256": item.sha256},
        )
        session.add(run)
        session.flush()
    field = ExtractedField(
        household_id=principal.household_id,
        document_id=item.id,
        ocr_run_id=run.id,
        field_key=payload.field_key.strip(),
        raw_text=payload.raw_text,
        candidate=payload.candidate,
        page_number=payload.page_number,
        bounding_box=payload.bounding_box,
        confidence=None,
        model_id=None,
        model_version=None,
        warnings=[item[:500] for item in payload.warnings],
    )
    session.add(field)
    item.status = "needs_review"
    session.flush()
    return _field_response(field)


def _validate_prescription_value(key: str, value: Any) -> None:
    if key == "schedule":
        try:
            rule = _APPROVED_SCHEDULE_RULE_ADAPTER.validate_python(value, extra="forbid")
            if rule.kind == "fixed":
                times = [time.fromisoformat(item) for item in rule.local_times]
                if (
                    any(t.tzinfo or t.second or t.microsecond for t in times)
                    or len(set(times)) != len(times)
                    or len(set(rule.weekdays)) != len(rule.weekdays)
                ):
                    raise ValueError
            if rule.kind == "interval" and rule.every_hours * 60 < 1:
                raise ValueError
        except (ValueError, InvalidOperation) as exc:
            raise HTTPException(
                422, "check the written timing and enter a valid schedule before confirming"
            ) from exc
    elif key == "dose_quantity":
        try:
            amount = Decimal(str(value))
            if not amount.is_finite() or amount <= 0:
                raise ValueError
        except (ValueError, InvalidOperation) as exc:
            raise HTTPException(422, "enter a positive numeric dose quantity") from exc
    elif key in REQUIRED_PRESCRIPTION_FIELDS or key == "instructions_as_written":
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(422, f"enter the reviewed {key.replace('_', ' ')}")
        if key == "dose_unit" and len(value) > 32:
            raise HTTPException(422, "dose unit must be at most 32 characters")
        if key == "medication_exact_wording" and len(value) > 500:
            raise HTTPException(422, "medication wording must be at most 500 characters")
        if key == "instructions_as_written" and len(value) > 1000:
            raise HTTPException(422, "instructions must be at most 1000 characters")


@router.post(
    "/documents/{document_id}/fields/{field_id}/review", response_model=ExtractedFieldResponse
)
def review_field(
    document_id: UUID,
    field_id: UUID,
    payload: FieldReview,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ExtractedFieldResponse:
    item = _get_document(session, principal, document_id)
    field = session.scalar(
        select(ExtractedField).where(
            ExtractedField.id == field_id,
            ExtractedField.household_id == principal.household_id,
            ExtractedField.document_id == item.id,
        )
    )
    if field is None:
        raise HTTPException(status_code=404, detail="extracted field not found")
    if payload.decision == "corrected" and payload.reviewed_value is None:
        raise HTTPException(status_code=422, detail="a corrected field requires a reviewed value")
    reviewed = (
        payload.reviewed_value
        if payload.decision == "corrected"
        else field.candidate
        if payload.decision == "confirmed"
        else None
    )
    if item.document_type == "prescription" and payload.decision != "rejected":
        _validate_prescription_value(field.field_key, reviewed)
    field.review_status = payload.decision
    field.reviewed_value = reviewed
    field.reviewed_by = principal.account_id
    field.reviewed_at = datetime.now(UTC)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "document.field_reviewed",
        "extracted_field",
        field.id,
        {"document_id": str(item.id), "field_key": field.field_key, "decision": payload.decision},
    )
    return _field_response(field)


def _reviewed_field_projection(session: Session, document: Document) -> dict[str, Any]:
    rows = list(
        session.scalars(
            select(ExtractedField)
            .where(
                ExtractedField.household_id == document.household_id,
                ExtractedField.document_id == document.id,
                ExtractedField.review_status != "rejected",
            )
            .order_by(ExtractedField.reviewed_at, ExtractedField.created_at)
        )
    )
    projection: dict[str, Any] = {}
    for field in rows:
        if field.review_status == "pending":
            # Transcripts are source material. Every actual field, including
            # later proposals from a rescan, needs a separate decision.
            if field.field_key == "document_text":
                continue
            raise HTTPException(409, "review or reject pending prescription fields first")
        _validate_prescription_value(field.field_key, field.reviewed_value)
        if (
            (
                field.field_key in REQUIRED_PRESCRIPTION_FIELDS
                or field.field_key == "instructions_as_written"
            )
            and field.field_key in projection
            and projection[field.field_key] != field.reviewed_value
        ):
            label = field.field_key.replace("_", " ")
            raise HTTPException(409, f"reject the conflicting {label} before creating a draft")
        projection[field.field_key] = field.reviewed_value
    return projection


@router.post(
    "/documents/{document_id}/prescription-draft",
    response_model=PrescriptionVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_prescription_draft(
    document_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> PrescriptionVersionResponse:
    document = _get_document(session, principal, document_id)
    if document.document_type != "prescription":
        raise HTTPException(
            status_code=422, detail="only a prescription document can create this draft"
        )
    projection = _reviewed_field_projection(session, document)
    missing = sorted(REQUIRED_PRESCRIPTION_FIELDS - projection.keys())
    if missing:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "review every required prescription field before creating a version",
                "missing_fields": missing,
            },
        )
    # Two concurrent drafts for the same profile can otherwise both read the
    # same MAX(version_number) and pick the same next number, tripping the
    # unique (household_id, profile_id, version_number) constraint as an
    # unhandled integrity error. Locking the profile row first serializes
    # this read-then-insert the same way regimen creation and travel-context
    # creation already do for their own profile-scoped races.
    lock_profile(session, principal.household_id, document.profile_id)
    next_version = (
        session.scalar(
            select(func.max(PrescriptionVersion.version_number)).where(
                PrescriptionVersion.household_id == principal.household_id,
                PrescriptionVersion.profile_id == document.profile_id,
            )
        )
        or 0
    ) + 1
    version = PrescriptionVersion(
        household_id=principal.household_id,
        profile_id=document.profile_id,
        document_id=document.id,
        version_number=next_version,
        status="draft",
        source_sha256=document.sha256,
        reviewed_fields=projection,
    )
    session.add(version)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "prescription.draft_created",
        "prescription_version",
        version.id,
        {"document_id": str(document.id), "version_number": next_version},
    )
    return _prescription_response(version)


def _get_prescription(
    session: Session,
    household_id: UUID,
    prescription_id: UUID,
    *,
    for_update: bool = False,
) -> PrescriptionVersion:
    statement = select(PrescriptionVersion).where(
        PrescriptionVersion.id == prescription_id,
        PrescriptionVersion.household_id == household_id,
    )
    if for_update:
        # populate_existing matters as much as the lock: with_for_update()
        # locks the row in the database, but SQLAlchemy would still hand back
        # attribute values already cached in this session's identity map, so
        # a status read after the lock could be the pre-lock value.
        statement = statement.with_for_update().execution_options(populate_existing=True)
    version = session.scalar(statement)
    if version is None:
        raise HTTPException(status_code=404, detail="prescription version not found")
    return version


@router.get("/prescriptions", response_model=list[PrescriptionVersionResponse])
def list_prescriptions(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> list[PrescriptionVersionResponse]:
    statement = select(PrescriptionVersion).where(
        PrescriptionVersion.household_id == principal.household_id
    )
    if profile_id is not None:
        require_profile_capability(
            session,
            principal,
            profile_id,
            action="view_documents",
            category="documents",
        )
        statement = statement.where(PrescriptionVersion.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_documents", category="documents"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(PrescriptionVersion.profile_id.in_(scope))
    return [
        _prescription_response(item)
        for item in session.scalars(statement.order_by(PrescriptionVersion.created_at.desc()))
    ]


@router.post("/prescriptions/{prescription_id}/approve", response_model=PrescriptionVersionResponse)
def approve_prescription(
    prescription_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> PrescriptionVersionResponse:
    # Lock before reading the status, for the same reason activation does.
    # Two concurrent approvals would both read "draft" and both write the
    # approval fields and the document status; worse, an approval overlapping
    # any other status transition can overwrite the state that transition
    # just committed. The lock makes the second request observe the first's
    # write and fall into the 409 below.
    version = _get_prescription(session, principal.household_id, prescription_id, for_update=True)
    if version.status != "draft":
        raise HTTPException(status_code=409, detail="only a draft prescription can be approved")
    document = session.get(Document, version.document_id)
    assert document is not None
    if document.sha256 != version.source_sha256:
        raise HTTPException(status_code=409, detail="prescription source integrity check failed")
    version.status = "approved"
    version.approved_by = principal.account_id
    version.approved_at = datetime.now(UTC)
    document.status = "reviewed"
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "prescription.approved",
        "prescription_version",
        version.id,
        {"document_id": str(document.id)},
    )
    return _prescription_response(version)


@router.post(
    "/prescriptions/{prescription_id}/activate",
    response_model=RegimenResponse,
    status_code=status.HTTP_201_CREATED,
)
def activate_prescription(
    prescription_id: UUID,
    payload: PrescriptionActivation,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RegimenResponse:
    # Lock the version row before reading its status: nothing links the
    # regimen this creates back to the prescription uniquely, so two
    # concurrent activations could both read "approved", both call
    # create_regimen_record(), and both commit -- leaving one reviewed
    # prescription with two active regimens, duplicate scheduled doses and
    # duplicate inventory consumption. Holding the row lock across the
    # check and the status write makes the second request observe
    # "activated" and fall into the 409 below.
    version = _get_prescription(session, principal.household_id, prescription_id, for_update=True)
    if version.status != "approved":
        raise HTTPException(
            status_code=409,
            detail="a prescription must be explicitly approved before activation",
        )
    if payload.regimen.profile_id != version.profile_id:
        raise HTTPException(
            status_code=422, detail="regimen profile does not match the prescription"
        )
    # `version.profile_id` is only the profile the document was uploaded
    # against -- set at upload time and never itself reviewed. The
    # mandatory "subject" reviewed field is free text a human confirmed or
    # corrected from the source document, so it is the actual review
    # boundary against a wrong upload-time profile pick: without this
    # check, activation only ever proves the request targets whatever
    # profile the document happened to be attached to, not that the
    # document is actually about that person.
    subject_profile = session.get(Profile, version.profile_id)
    assert subject_profile is not None
    reviewed_subject = version.reviewed_fields.get("subject")
    if (
        not isinstance(reviewed_subject, str)
        or reviewed_subject.strip().casefold() != subject_profile.display_name.strip().casefold()
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "reviewed prescription subject does not match the profile being activated; "
                "correct the reviewed subject or the document's profile before activating"
            ),
        )
    medication = session.scalar(
        select(Medication).where(
            Medication.id == payload.regimen.medication_id,
            Medication.household_id == principal.household_id,
        )
    )
    if medication is None:
        raise HTTPException(status_code=404, detail="medication not found")
    approved_wording = version.reviewed_fields.get("medication_exact_wording")
    if (
        not isinstance(approved_wording, str)
        or medication.exact_wording.strip() != approved_wording.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="selected medication wording does not match the approved source wording",
        )
    assert payload.regimen.schedule is not None
    approved_quantity = version.reviewed_fields.get("dose_quantity")
    approved_unit = version.reviewed_fields.get("dose_unit")
    prescribed_variant = payload.regimen.schedule.dose_variants[0]
    try:
        approved_decimal = Decimal(str(approved_quantity))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409, detail="approved prescription dose quantity is invalid"
        ) from exc
    if approved_decimal != prescribed_variant.prescribed_quantity or (
        not isinstance(approved_unit, str)
        or approved_unit.strip() != prescribed_variant.prescribed_unit.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="regimen prescribed dose does not match the approved prescription",
        )
    if len(payload.regimen.schedule.dose_variants) != 1:
        raise HTTPException(
            status_code=409,
            detail="regimen must have exactly the one dose variant that was approved",
        )
    approved_schedule_raw = version.reviewed_fields.get("schedule")
    try:
        approved_rule = _APPROVED_SCHEDULE_RULE_ADAPTER.validate_python(approved_schedule_raw)
        approved_regimen = RegimenCreate(
            profile_id=payload.regimen.profile_id,
            medication_id=payload.regimen.medication_id,
            schedule_rule=approved_rule,
            dose_quantity=approved_decimal,
            dose_unit=approved_unit,
            home_timezone=payload.regimen.home_timezone,
            timezone_behavior=payload.regimen.timezone_behavior,
            start_at=payload.regimen.start_at,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=409, detail="approved prescription schedule is invalid"
        ) from exc
    assert approved_regimen.schedule is not None
    if [_rule_shape(rule) for rule in payload.regimen.schedule.rules] != [
        _rule_shape(rule) for rule in approved_regimen.schedule.rules
    ]:
        raise HTTPException(
            status_code=409,
            detail="regimen schedule does not match the approved prescription",
        )
    approved_instructions = version.reviewed_fields.get("instructions_as_written")
    if (
        isinstance(approved_instructions, str)
        and (payload.regimen.instructions_as_written or "").strip() != approved_instructions.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail="regimen instructions do not match the approved prescription",
        )
    response = create_regimen_record(
        payload.regimen,
        principal,
        session,
        prescription_version_id=version.id,
    )
    version.status = "activated"
    version.activated_at = datetime.now(UTC)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "prescription.activated",
        "prescription_version",
        version.id,
        {"regimen_id": str(response.id)},
    )
    return response
