"""Regimen lifecycle.

A regimen is the link between a profile, a medication, and a schedule. The
lifecycle here enforces the project's second safety rule: a new prescription
never silently stops or replaces an active regimen.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
)
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import Regimen, RoutineAnchor, TravelContext
from dosehearth.routers.household import _get_profile, get_medication, lock_profile
from dosehearth.routers.routines import lock_anchor
from dosehearth.schemas import (
    CalendarScheduleRuleV2,
    ElapsedScheduleRuleV2,
    FixedScheduleRule,
    IntervalScheduleRule,
    PrnScheduleRule,
    PrnScheduleRuleV2,
    RegimenCreate,
    RegimenResponse,
    RegimenStop,
    RelativeScheduleRuleV2,
    ScheduleRuleV2,
)
from dosehearth.services import (
    ServiceError,
    conversion_graph,
    parse_schedule_plan,
    record_audit,
)

router = APIRouter(prefix="/api/v1/regimens", tags=["regimens"])


def _v1_compat_schedule_rule(rule: ScheduleRuleV2) -> dict:
    """Reduce a single V2 rule back to its V1 shape when one exists.

    Legacy clients (including the mobile app's travel-local detection) key
    off the V1 ``kind`` values. Regimens migrated from V1 now carry a V2
    ``calendar``/``elapsed_interval``/``prn`` rule that is otherwise
    identical to the old V1 rule, so translate those back rather than
    exposing the V2 shape and silently breaking that detection.
    """

    if (
        isinstance(rule, CalendarScheduleRuleV2)
        and rule.recurrence.kind in {"daily", "weekly"}
        # The V1 fixed rule has no interval field (it is implicitly every
        # day or every week); an every-N recurrence would silently be
        # reported to legacy clients as every single day/week.
        and rule.recurrence.interval == 1
        and not rule.included_dates
        and not rule.excluded_dates
        and rule.active_from is None
        and rule.active_until is None
    ):
        weekdays = (
            list(range(7))
            if rule.recurrence.kind == "daily"
            else sorted(rule.recurrence.weekdays)
        )
        return FixedScheduleRule(
            local_times=rule.local_times,
            weekdays=weekdays,
            ambiguous_time_policy=rule.ambiguous_time_policy,
        ).model_dump(mode="json")
    if isinstance(rule, ElapsedScheduleRuleV2):
        return IntervalScheduleRule(
            anchor_utc=rule.anchor_utc,
            every_hours=rule.every_minutes / Decimal(60),
        ).model_dump(mode="json")
    if isinstance(rule, PrnScheduleRuleV2):
        return PrnScheduleRule(
            max_doses=rule.max_doses,
            rolling_window_hours=rule.rolling_window_hours,
            minimum_interval_hours=rule.minimum_interval_hours,
        ).model_dump(mode="json")
    return rule.model_dump(mode="json")


def _to_response(
    regimen: Regimen, *, travel_context_unresolved: bool = False
) -> RegimenResponse:
    schedule = parse_schedule_plan(regimen.schedule_rule)
    # regimen.dose_quantity/dose_unit are the V1 compatibility columns, and
    # RegimenCreate populates them from the default variant's *inventory*
    # amount. Echoing them here reported "2 tablets" for a variant that
    # prescribes 10 mg and consumes two tablets, while /schedule aliases the
    # same fields to the prescribed values -- so the mobile regimen card and
    # the dose list disagreed about the same regimen. Report the prescribed
    # dose, which is what these fields mean to a reader. The columns
    # themselves are untouched: inventory decrementing still needs them.
    default_variant = schedule.dose_variants[0]
    return RegimenResponse(
        travel_context_unresolved=travel_context_unresolved,
        id=regimen.id,
        profile_id=regimen.profile_id,
        medication_id=regimen.medication_id,
        prescription_version_id=regimen.prescription_version_id,
        medication_wording=regimen.medication.exact_wording,
        status=regimen.status,
        schedule=schedule,
        schedule_rule=_v1_compat_schedule_rule(schedule.rules[0]),
        dose_quantity=default_variant.prescribed_quantity,
        dose_unit=default_variant.prescribed_unit,
        home_timezone=regimen.home_timezone,
        timezone_behavior=regimen.timezone_behavior,
        instructions_as_written=regimen.instructions_as_written,
        reminder_policy=regimen.reminder_policy,
        start_at=regimen.start_at,
        end_at=regimen.end_at,
        stopped_at=regimen.stopped_at,
        allowed_actions=regimen.allowed_actions,
    )


@router.get("", response_model=list[RegimenResponse])
def list_regimens(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    include_stopped: bool = False,
    session: Session = Depends(get_db),
) -> list[RegimenResponse]:
    statement = select(Regimen).where(Regimen.household_id == principal.household_id)
    if profile_id is not None:
        require_profile_capability(
            session,
            principal,
            profile_id,
            action="view_schedule",
            category="medications",
        )
        statement = statement.where(Regimen.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_schedule", category="medications"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(Regimen.profile_id.in_(scope))
    if not include_stopped:
        statement = statement.where(Regimen.status == "active")
    regimens = list(session.scalars(statement.order_by(Regimen.start_at)))

    # Tell the client explicitly which active travel-local regimens currently
    # have no verified travel context, instead of leaving it to infer that
    # from an empty occurrence list. The mobile client used to conclude
    # "unresolved" whenever an active travel_local regimen produced no
    # occurrence in the fetched horizon, which is also true of a PRN-only
    # rule, a future-dated specific-date rule, and a routine-relative rule
    # with no anchor event yet -- so it told people to add a travel timezone
    # they had already verified.
    now = datetime.now(UTC)
    unresolved_candidates = {
        item.profile_id
        for item in regimens
        if item.timezone_behavior == "travel_local" and item.status == "active"
    }
    covered_profiles: set[UUID] = set()
    if unresolved_candidates:
        covered_profiles = set(
            session.scalars(
                select(TravelContext.profile_id).where(
                    TravelContext.household_id == principal.household_id,
                    TravelContext.profile_id.in_(unresolved_candidates),
                    TravelContext.effective_from <= now,
                    or_(
                        TravelContext.effective_until.is_(None),
                        TravelContext.effective_until > now,
                    ),
                )
            )
        )
    return [
        _to_response(
            item,
            travel_context_unresolved=(
                item.timezone_behavior == "travel_local"
                and item.status == "active"
                and item.profile_id not in covered_profiles
            ),
        )
        for item in regimens
    ]


@router.post("", response_model=RegimenResponse, status_code=status.HTTP_201_CREATED)
def create_regimen(
    payload: RegimenCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RegimenResponse:
    return create_regimen_record(payload, principal, session)


def create_regimen_record(
    payload: RegimenCreate,
    principal: RequireManager,
    session: Session,
    *,
    prescription_version_id: UUID | None = None,
) -> RegimenResponse:
    """Shared activation path for manual and reviewed-document regimens."""

    profile = _get_profile(session, principal.household_id, payload.profile_id)
    locked_archived_at = lock_profile(session, principal.household_id, profile.id)
    medication = get_medication(session, principal.household_id, payload.medication_id)
    if locked_archived_at is not None:
        raise HTTPException(status_code=409, detail="cannot add a regimen to an archived profile")

    if payload.end_at is not None and payload.end_at <= payload.start_at:
        raise HTTPException(status_code=422, detail="end_at must be after start_at")

    assert payload.schedule is not None
    assert payload.dose_quantity is not None
    assert payload.dose_unit is not None
    graph = conversion_graph(medication)
    for variant in payload.schedule.dose_variants:
        try:
            graph.factor(variant.inventory_unit, medication.canonical_unit)
        except ValueError as error:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"dose variant {variant.label!r} consumes {variant.inventory_unit!r}, "
                    f"which cannot be converted to the medication's canonical unit "
                    f"{medication.canonical_unit!r}"
                ),
            ) from error

    anchor_ids = {
        rule.routine_anchor_id
        for rule in payload.schedule.rules
        if isinstance(rule, RelativeScheduleRuleV2)
    }
    if anchor_ids:
        # Lock in a fixed order (sorted) so two regimens referencing an
        # overlapping set of anchors can't deadlock against each other.
        # Without this, one manager archiving an anchor and another
        # creating a regimen that references it can each validate before
        # either writes, leaving an active regimen tied to an archived
        # anchor that is invisible to normal anchor lists.
        for locked_anchor_id in sorted(anchor_ids):
            lock_anchor(session, principal.household_id, locked_anchor_id)
        valid_anchor_ids = set(
            session.scalars(
                select(RoutineAnchor.id).where(
                    RoutineAnchor.household_id == principal.household_id,
                    RoutineAnchor.profile_id == profile.id,
                    RoutineAnchor.id.in_(anchor_ids),
                    RoutineAnchor.archived_at.is_(None),
                )
            )
        )
        missing = anchor_ids - valid_anchor_ids
        if missing:
            raise HTTPException(
                status_code=422,
                detail="relative rules must reference active routine anchors for this profile",
            )

    conflicting = list(
        session.scalars(
            select(Regimen).where(
                Regimen.household_id == principal.household_id,
                Regimen.profile_id == profile.id,
                Regimen.medication_id == medication.id,
                Regimen.status == "active",
            )
        )
    )
    superseded = _resolve_supersession(payload, conflicting)

    regimen = Regimen(
        household_id=principal.household_id,
        profile_id=profile.id,
        medication_id=medication.id,
        prescription_version_id=prescription_version_id,
        schedule_rule=payload.schedule.model_dump(mode="json"),
        dose_quantity=payload.dose_quantity,
        dose_unit=payload.dose_unit,
        home_timezone=payload.home_timezone,
        timezone_behavior=payload.timezone_behavior,
        instructions_as_written=payload.instructions_as_written,
        reminder_policy=payload.reminder_policy.model_dump(mode="json"),
        start_at=payload.start_at,
        end_at=payload.end_at,
        allowed_actions=payload.allowed_actions,
    )
    session.add(regimen)
    session.flush()

    if superseded is not None:
        _stop(session, superseded, principal.account_id, reason=f"superseded by {regimen.id}")
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "regimen.superseded",
            "regimen",
            superseded.id,
            {"replaced_by": str(regimen.id)},
        )

    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "regimen.created",
        "regimen",
        regimen.id,
        {
            "profile_id": str(profile.id),
            "medication_id": str(medication.id),
            "prescription_version_id": (
                str(prescription_version_id) if prescription_version_id else None
            ),
        },
    )
    return _to_response(regimen)


def _resolve_supersession(payload: RegimenCreate, conflicting: list[Regimen]) -> Regimen | None:
    if not conflicting:
        return None

    if payload.supersedes_regimen_id is not None:
        target = next(
            (item for item in conflicting if item.id == payload.supersedes_regimen_id), None
        )
        if target is None:
            raise HTTPException(
                status_code=422,
                detail="supersedes_regimen_id does not name an active regimen "
                "for this profile and medication",
            )
        return target

    if payload.acknowledge_concurrent:
        return None

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "an active regimen already exists for this profile and medication. "
            "Set supersedes_regimen_id to replace it, or acknowledge_concurrent "
            "to run both. DoseHearth will not replace a regimen silently."
        ),
    )


@router.post("/{regimen_id}/stop", response_model=RegimenResponse)
def stop_regimen(
    regimen_id: UUID,
    payload: RegimenStop,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RegimenResponse:
    regimen = get_regimen(session, principal.household_id, regimen_id)
    if regimen.status != "active":
        raise HTTPException(status_code=409, detail="regimen is already stopped")
    _stop(session, regimen, principal.account_id, reason=payload.reason)
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "regimen.stopped",
        "regimen",
        regimen.id,
        {"reason": payload.reason},
    )
    return _to_response(regimen)


def _stop(session: Session, regimen: Regimen, account_id: UUID, reason: str | None) -> None:
    regimen.status = "stopped"
    regimen.stopped_at = datetime.now(UTC)
    regimen.stopped_by = account_id
    session.flush()


def get_regimen(session: Session, household_id: UUID, regimen_id: UUID) -> Regimen:
    regimen = session.scalar(
        select(Regimen).where(Regimen.id == regimen_id, Regimen.household_id == household_id)
    )
    if regimen is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="regimen not found")
    return regimen


def service_error(error: ServiceError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=str(error))
