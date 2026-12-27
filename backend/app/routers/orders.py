"""Authenticated order preview, placement, tracking, and cancellation routes (T07)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import get_current_user
from backend.app.models import User
from backend.app.order_schemas import (
    CancelOrderRequest,
    CancellationConsentResponse,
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
    issue_cancellation_consent,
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


TERMINAL_ORDER_STATES = frozenset({"DELIVERED", "CANCELLED"})


@router.get("/{order_id}/events")
async def stream_order_events(
    order_id: str,
    request: Request,
    poll_seconds: float = Query(default=3.0, ge=0.2, le=30.0),
    max_seconds: int = Query(default=900, ge=1, le=1800),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> StreamingResponse:
    """G3: push live status changes for one caller-owned order via Server-Sent Events.

    Emits ``status`` (full order snapshot) whenever the lifecycle advances,
    ``heartbeat`` every ~15s, and ``end`` on a terminal state or after
    ``max_seconds``. Ownership is checked before streaming starts; a foreign or
    unknown order returns 404 exactly like ``GET /api/orders/{id}``.
    """
    settings = get_settings()
    owner = SimpleNamespace(id=current_user.id)
    try:
        first = get_order(session, owner, order_id, settings=settings)  # type: ignore[arg-type]
    except OrderServiceError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.to_payload()) from exc
    finally:
        session.close()  # never hold a pooled connection while idle-streaming

    def _sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"

    async def generator() -> AsyncIterator[str]:
        last_status = first.status
        yield _sse("status", first.model_dump(mode="json"))
        if last_status in TERMINAL_ORDER_STATES:
            yield _sse("end", {"order_id": order_id, "status": last_status, "reason": "terminal"})
            return
        started = time.monotonic()
        last_beat = started
        while time.monotonic() - started < max_seconds:
            await asyncio.sleep(poll_seconds)
            if await request.is_disconnected():
                return
            try:
                snapshot = get_order(session, owner, order_id, settings=settings)  # type: ignore[arg-type]
            except OrderServiceError:
                yield _sse("end", {"order_id": order_id, "reason": "unavailable"})
                return
            finally:
                session.close()
            if snapshot.status != last_status:
                last_status = snapshot.status
                yield _sse("status", snapshot.model_dump(mode="json"))
                if last_status in TERMINAL_ORDER_STATES:
                    yield _sse("end", {"order_id": order_id, "status": last_status, "reason": "terminal"})
                    return
            elif time.monotonic() - last_beat >= 15:
                last_beat = time.monotonic()
                yield _sse("heartbeat", {"order_id": order_id, "status": last_status})
        yield _sse("end", {"order_id": order_id, "status": last_status, "reason": "timeout"})

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/{order_id}/cancel-consent",
    response_model=CancellationConsentResponse,
    status_code=status.HTTP_201_CREATED,
)
def request_cancellation_consent(
    order_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CancellationConsentResponse:
    """Step 1 of 2: after the user explicitly agrees, issue a single-use token for this order."""
    try:
        return issue_cancellation_consent(session, current_user, order_id, settings=get_settings())
    except OrderServiceError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.to_payload()) from exc


@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel_user_order(
    order_id: str,
    payload: CancelOrderRequest = CancelOrderRequest(),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    """Step 2 of 2: cancel a caller-owned order with its cancellation token.

    Allowed only in PLACED, ACCEPTED or PREPARING. Without a valid token for this user
    and this order, nothing is cancelled (428 CANCELLATION_CONFIRMATION_REQUIRED).
    """
    try:
        return cancel_order(
            session,
            current_user,
            order_id,
            cancellation_token=payload.cancellation_token,
            reason=payload.reason,
            settings=get_settings(),
        )
    except OrderServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc
