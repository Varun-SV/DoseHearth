"""Stock lots, explicit inventory transactions, and run-out forecasts."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_medication_ids,
    require_medication_access,
)
from dosehearth.auth import CurrentPrincipal, RequireMember
from dosehearth.db import get_db
from dosehearth.models import InventoryTransaction, StockLot
from dosehearth.schemas import (
    InventoryForecastResponse,
    StockAdjustment,
    StockLotCreate,
    StockLotResponse,
)
from dosehearth.services import ServiceError, forecast_medication, record_audit

router = APIRouter(prefix="/api/v1/inventory", tags=["inventory"])


def _to_response(lot: StockLot) -> StockLotResponse:
    return StockLotResponse(
        id=lot.id,
        medication_id=lot.medication_id,
        quantity=lot.quantity,
        canonical_unit=lot.canonical_unit,
        batch_number=lot.batch_number,
        expires_on=(
            datetime.combine(lot.expires_on, datetime.min.time(), tzinfo=UTC)
            if lot.expires_on
            else None
        ),
        acquired_on=(
            datetime.combine(lot.acquired_on, datetime.min.time(), tzinfo=UTC)
            if lot.acquired_on
            else None
        ),
        location=lot.location,
    )


@router.get("/lots", response_model=list[StockLotResponse])
def list_lots(
    principal: CurrentPrincipal,
    medication_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> list[StockLotResponse]:
    statement = select(StockLot).where(StockLot.household_id == principal.household_id)
    if medication_id is not None:
        require_medication_access(session, principal, medication_id)
        statement = statement.where(StockLot.medication_id == medication_id)
    else:
        scope = accessible_medication_ids(session, principal)
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(StockLot.medication_id.in_(scope))
    return [_to_response(lot) for lot in session.scalars(statement.order_by(StockLot.expires_on))]


@router.post("/lots", response_model=StockLotResponse, status_code=status.HTTP_201_CREATED)
def create_lot(
    payload: StockLotCreate,
    principal: RequireMember,
    session: Session = Depends(get_db),
) -> StockLotResponse:
    require_medication_access(session, principal, payload.medication_id)
    lot = StockLot(
        household_id=principal.household_id,
        medication_id=payload.medication_id,
        canonical_unit=payload.canonical_unit,
        quantity=payload.quantity,
        batch_number=payload.batch_number,
        expires_on=payload.expires_on.date() if payload.expires_on else None,
        acquired_on=payload.acquired_on.date() if payload.acquired_on else None,
        location=payload.location,
    )
    session.add(lot)
    session.flush()

    # Every quantity change is recorded as a transaction, including the opening
    # balance, so the ledger always explains the current count.
    session.add(
        InventoryTransaction(
            household_id=principal.household_id,
            stock_lot_id=lot.id,
            transaction_type="purchase",
            quantity_delta=payload.quantity,
            canonical_unit=payload.canonical_unit,
            occurred_at=datetime.now(UTC),
        )
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "inventory.lot_created",
        "stock_lot",
        lot.id,
    )
    return _to_response(lot)


@router.post("/lots/{lot_id}/adjust", response_model=StockLotResponse)
def adjust_lot(
    lot_id: UUID,
    payload: StockAdjustment,
    principal: RequireMember,
    session: Session = Depends(get_db),
) -> StockLotResponse:
    lot = session.scalar(
        select(StockLot).where(
            StockLot.id == lot_id, StockLot.household_id == principal.household_id
        )
    )
    if lot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="stock lot not found")
    require_medication_access(session, principal, lot.medication_id)

    new_quantity = lot.quantity + payload.quantity_delta
    if new_quantity < 0:
        raise HTTPException(
            status_code=422,
            detail=f"adjustment would take the lot below zero (have {lot.quantity})",
        )

    lot.quantity = new_quantity
    session.add(
        InventoryTransaction(
            household_id=principal.household_id,
            stock_lot_id=lot.id,
            transaction_type=payload.transaction_type,
            quantity_delta=payload.quantity_delta,
            canonical_unit=lot.canonical_unit,
            occurred_at=datetime.now(UTC),
        )
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "inventory.adjusted",
        "stock_lot",
        lot.id,
        {"delta": str(payload.quantity_delta), "type": payload.transaction_type},
    )
    return _to_response(lot)


@router.get("/forecast/{medication_id}", response_model=InventoryForecastResponse)
def forecast(
    medication_id: UUID,
    principal: CurrentPrincipal,
    expiry_warning_days: int = Query(default=30, ge=0, le=3650),
    session: Session = Depends(get_db),
) -> InventoryForecastResponse:
    """Project run-out from recorded stock and the active regimens.

    Daily use is derived from the schedule the household entered, never
    estimated, so the number always traces back to their own data.
    """

    medication = require_medication_access(session, principal, medication_id)
    try:
        # Access to the medication is binary (require_medication_access 404s
        # otherwise), so once granted the forecast must reflect true total
        # consumption from every regimen against the shared stock, not just
        # the regimens tied to profiles this caller can otherwise see.
        result = forecast_medication(
            session,
            principal.household_id,
            medication,
            expiry_warning_days=expiry_warning_days,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return InventoryForecastResponse(**result)
