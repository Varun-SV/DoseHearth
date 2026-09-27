"""Stock lots, explicit inventory transactions, and run-out forecasts."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from dosehearth.access import (
    accessible_medication_ids,
    accessible_profile_ids_for_capability,
    require_medication_access,
)
from dosehearth.auth import CurrentPrincipal, RequireCaregiver
from dosehearth.db import get_db
from dosehearth.models import Account, InventoryTransaction, StockLot
from dosehearth.schemas import (
    InventoryForecastResponse,
    InventoryTransactionResponse,
    StockAdjustment,
    StockLotCreate,
    StockLotResponse,
)
from dosehearth.services import (
    ServiceError,
    conversion_graph,
    forecast_medication,
    record_audit,
)

router = APIRouter(prefix="/api/v1/inventory", tags=["inventory"])


def _to_response(lot: StockLot) -> StockLotResponse:
    return StockLotResponse(
        id=lot.id,
        medication_id=lot.medication_id,
        quantity=lot.quantity,
        canonical_unit=lot.canonical_unit,
        batch_number=lot.batch_number,
        expires_on=lot.expires_on,
        acquired_on=lot.acquired_on,
        location=lot.location,
    )


def _transaction_response(
    session: Session, transaction: InventoryTransaction, lot: StockLot
) -> InventoryTransactionResponse:
    actor = (
        session.get(Account, transaction.actor_account_id)
        if transaction.actor_account_id is not None
        else None
    )
    return InventoryTransactionResponse(
        id=transaction.id,
        stock_lot_id=transaction.stock_lot_id,
        medication_id=lot.medication_id,
        dose_event_id=transaction.dose_event_id,
        reverses_transaction_id=transaction.reverses_transaction_id,
        actor_account_id=transaction.actor_account_id,
        actor_display_name=actor.display_name if actor else None,
        transaction_type=transaction.transaction_type,
        quantity_delta=transaction.quantity_delta,
        canonical_unit=transaction.canonical_unit,
        quantity_before=transaction.quantity_before,
        quantity_after=transaction.quantity_after,
        note=transaction.note,
        occurred_at=transaction.occurred_at,
    )


@router.get("/lots", response_model=list[StockLotResponse])
def list_lots(
    principal: CurrentPrincipal,
    medication_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> list[StockLotResponse]:
    statement = select(StockLot).where(StockLot.household_id == principal.household_id)
    if medication_id is not None:
        require_medication_access(
            session,
            principal,
            medication_id,
            action="view_inventory",
            category="inventory",
        )
        statement = statement.where(StockLot.medication_id == medication_id)
    else:
        scope = accessible_medication_ids(
            session, principal, action="view_inventory", category="inventory"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(StockLot.medication_id.in_(scope))
    return [_to_response(lot) for lot in session.scalars(statement.order_by(StockLot.expires_on))]


@router.post("/lots", response_model=StockLotResponse, status_code=status.HTTP_201_CREATED)
def create_lot(
    payload: StockLotCreate,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> StockLotResponse:
    medication = require_medication_access(
        session,
        principal,
        payload.medication_id,
        action="manage_inventory",
        category="inventory",
    )
    try:
        conversion_graph(medication).factor(
            payload.canonical_unit,
            medication.canonical_unit,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail=(
                f"stock unit {payload.canonical_unit!r} cannot be converted to "
                f"the medication's canonical unit {medication.canonical_unit!r}"
            ),
        ) from error
    lot = StockLot(
        household_id=principal.household_id,
        medication_id=payload.medication_id,
        canonical_unit=payload.canonical_unit,
        quantity=payload.quantity,
        batch_number=payload.batch_number,
        expires_on=payload.expires_on,
        acquired_on=payload.acquired_on,
        location=payload.location,
    )
    session.add(lot)
    session.flush()

    # Every quantity change is recorded, including the opening balance, so the
    # ledger always explains the current count.
    session.add(
        InventoryTransaction(
            household_id=principal.household_id,
            stock_lot_id=lot.id,
            actor_account_id=principal.account_id,
            transaction_type="purchase",
            quantity_delta=payload.quantity,
            canonical_unit=payload.canonical_unit,
            quantity_before=0,
            quantity_after=payload.quantity,
            note=payload.note,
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
        {"quantity": str(payload.quantity), "unit": payload.canonical_unit},
    )
    return _to_response(lot)


@router.post("/lots/{lot_id}/adjust", response_model=StockLotResponse)
def adjust_lot(
    lot_id: UUID,
    payload: StockAdjustment,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> StockLotResponse:
    lot = session.scalar(
        select(StockLot)
        .where(StockLot.id == lot_id, StockLot.household_id == principal.household_id)
        .with_for_update()
    )
    if lot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="stock lot not found")
    require_medication_access(
        session,
        principal,
        lot.medication_id,
        action="manage_inventory",
        category="inventory",
    )

    previous_quantity = lot.quantity
    new_quantity = previous_quantity + payload.quantity_delta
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
            actor_account_id=principal.account_id,
            transaction_type=payload.transaction_type,
            quantity_delta=payload.quantity_delta,
            canonical_unit=lot.canonical_unit,
            quantity_before=previous_quantity,
            quantity_after=new_quantity,
            note=payload.note,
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
        {
            "before": str(previous_quantity),
            "delta": str(payload.quantity_delta),
            "after": str(new_quantity),
            "type": payload.transaction_type,
        },
    )
    try:
        session.flush()
    except StaleDataError as error:
        raise HTTPException(
            status_code=409,
            detail="stock changed on another device; refresh and retry the adjustment",
        ) from error
    return _to_response(lot)


@router.get("/transactions", response_model=list[InventoryTransactionResponse])
def list_transactions(
    principal: CurrentPrincipal,
    medication_id: UUID | None = None,
    stock_lot_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_db),
) -> list[InventoryTransactionResponse]:
    """Return the inspectable stock ledger for inventory the caller may manage."""

    statement = (
        select(InventoryTransaction, StockLot)
        .join(StockLot, StockLot.id == InventoryTransaction.stock_lot_id)
        .where(InventoryTransaction.household_id == principal.household_id)
    )

    if stock_lot_id is not None:
        lot = session.scalar(
            select(StockLot).where(
                StockLot.id == stock_lot_id,
                StockLot.household_id == principal.household_id,
            )
        )
        if lot is None:
            raise HTTPException(status_code=404, detail="stock lot not found")
        require_medication_access(
            session,
            principal,
            lot.medication_id,
            action="view_inventory",
            category="inventory",
        )
        statement = statement.where(InventoryTransaction.stock_lot_id == stock_lot_id)
    elif medication_id is not None:
        require_medication_access(
            session,
            principal,
            medication_id,
            action="view_inventory",
            category="inventory",
        )
        statement = statement.where(StockLot.medication_id == medication_id)
    else:
        scope = accessible_medication_ids(
            session, principal, action="view_inventory", category="inventory"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(StockLot.medication_id.in_(scope))

    rows = session.execute(
        statement.order_by(
            InventoryTransaction.occurred_at.desc(), InventoryTransaction.created_at.desc()
        ).limit(limit)
    ).all()
    return [_transaction_response(session, transaction, lot) for transaction, lot in rows]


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

    medication = require_medication_access(
        session,
        principal,
        medication_id,
        action="view_inventory",
        category="inventory",
    )
    try:
        result = forecast_medication(
            session,
            principal.household_id,
            medication,
            expiry_warning_days=expiry_warning_days,
            # A household medication record can back regimens for several
            # profiles. require_medication_access() only proves the caller
            # reaches this medication through *some* authorized profile, so
            # without this scope a caregiver granted view_inventory on one
            # profile would get daily consumption, forecastability and a
            # run-out date computed over other profiles' regimens too --
            # aggregate treatment information they cannot otherwise see, and
            # a number that depends on schedules they cannot view. Managers
            # get None here, which forecast_medication treats as
            # household-wide.
            profile_ids=accessible_profile_ids_for_capability(
                session, principal, action="view_inventory", category="inventory"
            ),
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return InventoryForecastResponse(**result)
