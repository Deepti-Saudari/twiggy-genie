"""Deterministic elapsed-time order lifecycle state machine (T07).

Valid forward flow:
    PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED

Valid cancellation transitions (enforced atomically in ``services/orders.py``):
    PLACED | ACCEPTED | PREPARING -> CANCELLED

No background worker is required; status advances monotonically on read using
configurable elapsed-time thresholds from ``Settings``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.db import utcnow
from backend.app.models import Order
from backend.app.order_schemas import OrderStageEvent
from backend.app.security import ensure_utc

ORDER_FLOW: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)

CANCELLABLE_STATES: frozenset[str] = frozenset({"PLACED", "ACCEPTED", "PREPARING"})
TERMINAL_STATES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})


def _threshold_for_stage(stage: str, settings: Settings) -> int:
    if stage == "ACCEPTED":
        return settings.accept_delay_sec
    if stage == "PREPARING":
        return settings.prep_start_sec
    if stage == "OUT_FOR_DELIVERY":
        return settings.dispatch_sec
    if stage == "DELIVERED":
        return settings.deliver_sec
    return 0


def target_status_for_elapsed(elapsed_seconds: float, settings: Settings) -> str:
    """Return the lifecycle status implied by elapsed seconds since placement."""
    if elapsed_seconds >= settings.deliver_sec:
        return "DELIVERED"
    if elapsed_seconds >= settings.dispatch_sec:
        return "OUT_FOR_DELIVERY"
    if elapsed_seconds >= settings.prep_start_sec:
        return "PREPARING"
    if elapsed_seconds >= settings.accept_delay_sec:
        return "ACCEPTED"
    return "PLACED"


def advance_order_lifecycle(
    session: Session,
    order: Order,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> Order:
    """Monotonically advance an active order based on elapsed time.

    Uses a conditional UPDATE keyed on the previously observed status so
    concurrent cancellation and lifecycle progression cannot overwrite each other.
    """
    if order.status in TERMINAL_STATES:
        return order

    current_now = ensure_utc(now) if now is not None else utcnow()
    placed_at = ensure_utc(order.placed_at)
    elapsed_sec = max(0.0, (current_now - placed_at).total_seconds())
    target_status = target_status_for_elapsed(elapsed_sec, settings)

    current_idx = ORDER_FLOW.index(order.status)
    target_idx = ORDER_FLOW.index(target_status)
    if target_idx <= current_idx:
        return order

    values: dict[str, object] = {
        "status": target_status,
        "updated_at": current_now,
    }
    stage_column_map = {
        "ACCEPTED": "accepted_at",
        "PREPARING": "preparing_at",
        "OUT_FOR_DELIVERY": "out_for_delivery_at",
        "DELIVERED": "delivered_at",
    }
    for stage in ORDER_FLOW[current_idx + 1 : target_idx + 1]:
        col_name = stage_column_map[stage]
        if getattr(order, col_name) is None:
            stage_ts = min(
                current_now,
                placed_at + timedelta(seconds=_threshold_for_stage(stage, settings)),
            )
            values[col_name] = stage_ts

    result = session.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.status == order.status,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        session.commit()
    else:
        session.rollback()
    session.refresh(order)
    return order


def build_timeline(order: Order) -> list[OrderStageEvent]:
    """Build a structured lifecycle timeline from persisted order timestamps."""
    timestamp_map: dict[str, datetime | None] = {
        "PLACED": ensure_utc(order.placed_at),
        "ACCEPTED": ensure_utc(order.accepted_at) if order.accepted_at else None,
        "PREPARING": ensure_utc(order.preparing_at) if order.preparing_at else None,
        "OUT_FOR_DELIVERY": (
            ensure_utc(order.out_for_delivery_at) if order.out_for_delivery_at else None
        ),
        "DELIVERED": ensure_utc(order.delivered_at) if order.delivered_at else None,
    }
    events = [
        OrderStageEvent(
            stage=stage,
            completed=timestamp_map[stage] is not None,
            timestamp=timestamp_map[stage],
        )
        for stage in ORDER_FLOW
    ]
    if order.status == "CANCELLED":
        events.append(
            OrderStageEvent(
                stage="CANCELLED",
                completed=True,
                timestamp=ensure_utc(order.cancelled_at) if order.cancelled_at else None,
            )
        )
    return events
