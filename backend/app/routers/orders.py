"""Authenticated order preview, placement, tracking, and cancellation routes (T07)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import get_current_user
from backend.app.models import User
from backend.app.order_schemas import (
    CancelOrderRequest,
    OrderListResponse,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
)
from backend.app.services.guards import GuardrailViolation
from backend.app.services.orders import (
    OrderServiceError,
    cancel_order,
    get_order,
    list_orders,
    place_order,
    preview_order,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_user_order(
    payload: OrderPreviewRequest = OrderPreviewRequest(),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderPreviewResponse:
    """Validate cart, calculate authoritative totals, and mint a confirmation ID."""
    try:
        return preview_order(
            session,
            current_user,
            delivery_address=payload.delivery_address,
            acknowledge_budget_overage=payload.acknowledge_budget_overage,
            settings=get_settings(),
        )
    except (OrderServiceError, GuardrailViolation) as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: PlaceOrderRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    """Atomically consume confirmation ID, create order snapshot, and clear cart."""
    try:
        return place_order(
            session,
            current_user,
            confirmation_id=payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
            idempotency_key=payload.idempotency_key,
            settings=get_settings(),
        )
    except (OrderServiceError, GuardrailViolation) as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc


@router.get("", response_model=OrderListResponse)
def list_user_orders(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderListResponse:
    """List orders belonging strictly to the authenticated user."""
    return list_orders(session, current_user, settings=get_settings())


@router.get("/{order_id}", response_model=OrderResponse)
def retrieve_order(
    order_id: str,
    response: Response,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    """Retrieve and deterministically advance one caller-owned order."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return get_order(session, current_user, order_id, settings=get_settings())
    except OrderServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc


@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel_user_order(
    order_id: str,
    payload: CancelOrderRequest = CancelOrderRequest(),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    """Cancel a caller-owned order when still in PLACED, ACCEPTED, or PREPARING."""
    try:
        return cancel_order(
            session,
            current_user,
            order_id,
            reason=payload.reason,
            settings=get_settings(),
        )
    except OrderServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc
