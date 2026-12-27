"""Order preview, secure confirmation IDs, atomic placement, tracking, and cancellation (T07).

Security & correctness guarantees:
- All prices and totals are recalculated from the database using ``Decimal``.
- Confirmation IDs are cryptographically random (``cnf_`` + 192-bit token),
  bound to ``(user_id, cart_snapshot_hash)``, expire after ``CONFIRMATION_TTL_SECONDS``
  (default 5 minutes), are invalidated on newer previews, and are consumed atomically
  in the same DB transaction as order creation and cart clearing.
- User budget overage is a soft warning requiring explicit acknowledgement before a
  confirmation ID is issued; high-value orders (> ₹2,000 default) independently require
  ``confirm_high_value=true`` at placement.
- SQLite & PostgreSQL compatible: conditional UPDATEs prevent double consumption and
  cancellation/lifecycle races without relying on DB-specific extensions.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, selectinload

from backend.app.cart_schemas import CartRestaurantSummary
from backend.app.config import Settings
from backend.app.db import utcnow
from backend.app.models import (
    AuditLog,
    Cart,
    CartItem,
    Dish,
    Order,
    OrderCancellationConsent,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from backend.app.order_schemas import (
    CancellationConsentResponse,
    OrderItemResponse,
    OrderListResponse,
    OrderPreviewItemResponse,
    OrderPreviewResponse,
    OrderResponse,
)
from backend.app.security import ensure_utc
from backend.app.services.eta import (
    aggregate_prep_minutes,
    calculate_eta,
    resolve_delivery_coords,
)
from backend.app.services.guards import (
    GuardrailViolation,
    enforce_dish_allowed_for_user,
    enforce_restaurant_orderable,
)
from backend.app.services.hours import RestaurantStatus
from backend.app.services.lifecycle import (
    CANCELLABLE_STATES,
    advance_order_lifecycle,
    build_timeline,
)


class OrderServiceError(Exception):
    """Structured domain exception returned safely by order endpoints."""

    def __init__(
        self,
        *,
        error_code: str,
        message: str,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        self.details = details or {}
        super().__init__(message)

    def to_payload(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": self.message,
            "details": self.details,
        }


def _record_order_audit(
    session: Session,
    *,
    user_id: str,
    action: str,
    outcome: str,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            user_id=user_id,
            actor="api",
            action=action,
            outcome=outcome,
            reason=reason,
            metadata_json=json.dumps(metadata) if metadata else None,
        )
    )


def _calculate_totals(
    subtotal_dec: Decimal, settings: Settings
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute (delivery_fee, tax, total) using exact Decimal arithmetic."""
    if settings.flat_delivery_fee_inr <= 0:
        delivery_fee = Decimal("0")
    elif (
        settings.free_delivery_threshold_inr > 0
        and subtotal_dec >= Decimal(settings.free_delivery_threshold_inr)
    ):
        delivery_fee = Decimal("0")
    else:
        delivery_fee = Decimal(settings.flat_delivery_fee_inr)

    tax_rate = Decimal(str(settings.tax_rate))
    tax = (subtotal_dec * tax_rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    total = subtotal_dec + delivery_fee + tax
    return delivery_fee, tax, total


def _resolve_delivery_address(
    *,
    requested_address: str | None,
    user: User,
) -> str:
    if requested_address and requested_address.strip():
        return requested_address.strip()
    if user.default_address and user.default_address.strip():
        return user.default_address.strip()
    return f"{user.city}, India"


def _compute_cart_snapshot_hash(
    *,
    user_id: str,
    restaurant_id: str,
    items: list[tuple[str, int, int]],  # (dish_id, quantity, unit_price)
    subtotal: int,
    delivery_fee: int,
    tax: int,
    total: int,
    delivery_address: str,
) -> str:
    """Compute deterministic SHA-256 hash over every price/item/target field."""
    canonical = {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "items": [
            {"dish_id": dish_id, "quantity": qty, "unit_price": unit_price}
            for dish_id, qty, unit_price in sorted(items, key=lambda t: t[0])
        ],
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "tax": tax,
        "total": total,
        "delivery_address": delivery_address,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _load_validated_cart_state(
    session: Session,
    user: User,
    *,
    settings: Settings,
    now: datetime,
) -> tuple[
    Cart,
    Restaurant,
    RestaurantStatus,
    list[tuple[CartItem, Dish, list[str], int, int]],
    int,
    int,
    int,
    int,
    int,
]:
    """Load user's cart from DB, re-check all guardrails, and compute authoritative totals."""
    cart = session.scalar(
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items)
            .selectinload(CartItem.dish)
            .selectinload(Dish.restaurant),
            selectinload(Cart.items)
            .selectinload(CartItem.dish)
            .selectinload(Dish.allergen_links),
        )
        .where(Cart.user_id == user.id)
        .execution_options(populate_existing=True)
    )
    if cart is None or not cart.items:
        raise OrderServiceError(
            error_code="CART_EMPTY",
            message="Your cart is empty. Add at least one item before previewing or placing an order.",
            http_status=400,
        )

    sorted_items = sorted(cart.items, key=lambda row: row.dish_id)
    restaurant_ids = {row.dish.restaurant_id for row in sorted_items}
    if len(restaurant_ids) != 1 or (
        cart.restaurant_id is not None and cart.restaurant_id not in restaurant_ids
    ):
        raise OrderServiceError(
            error_code="RESTAURANT_CONFLICT",
            message="All items in the cart must belong to a single restaurant.",
            http_status=409,
        )

    restaurant = sorted_items[0].dish.restaurant
    rest_status = enforce_restaurant_orderable(
        restaurant, settings=settings, now=now
    )

    enriched_items: list[tuple[CartItem, Dish, list[str], int, int]] = []
    subtotal_dec = Decimal("0")
    total_count = 0

    for item in sorted_items:
        dish = item.dish
        allergen_codes = sorted(link.allergen_code for link in dish.allergen_links)
        enforce_dish_allowed_for_user(
            user=user,
            dish=dish,
            dish_allergens=allergen_codes,
        )
        unit_price_dec = Decimal(dish.price)
        line_total_dec = unit_price_dec * Decimal(item.quantity)
        subtotal_dec += line_total_dec
        total_count += item.quantity
        enriched_items.append(
            (item, dish, allergen_codes, int(unit_price_dec), int(line_total_dec))
        )

    delivery_fee_dec, tax_dec, total_dec = _calculate_totals(subtotal_dec, settings)
    return (
        cart,
        restaurant,
        rest_status,
        enriched_items,
        total_count,
        int(subtotal_dec),
        int(delivery_fee_dec),
        int(tax_dec),
        int(total_dec),
    )


def _load_order_with_relations(session: Session, order_id: str, user_id: str) -> Order:
    order = session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.restaurant))
        .where(Order.id == order_id, Order.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise OrderServiceError(
            error_code="ORDER_NOT_FOUND",
            message=f"Order {order_id!r} not found.",
            http_status=404,
        )
    return order


def _serialize_order(order: Order) -> OrderResponse:
    items = [
        OrderItemResponse(
            dish_id=item.dish_id,
            dish_name=item.dish_name_snapshot,
            quantity=item.quantity,
            unit_price=item.unit_price_snapshot,
            item_subtotal=item.line_total,
        )
        for item in sorted(order.items, key=lambda row: (row.dish_id, row.id))
    ]
    item_count = sum(item.quantity for item in items)
    return OrderResponse(
        order_id=order.id,
        status=order.status,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        items=items,
        item_count=item_count,
        subtotal=order.subtotal,
        delivery_fee=order.delivery_fee,
        tax=order.tax,
        total=order.total,
        currency="INR",
        distance_km=order.distance_km,
        eta_minutes=order.eta_minutes,
        delivery_address=order.delivery_address,
        placed_at=ensure_utc(order.placed_at),
        accepted_at=ensure_utc(order.accepted_at) if order.accepted_at else None,
        preparing_at=ensure_utc(order.preparing_at) if order.preparing_at else None,
        out_for_delivery_at=(
            ensure_utc(order.out_for_delivery_at)
            if order.out_for_delivery_at
            else None
        ),
        delivered_at=ensure_utc(order.delivered_at) if order.delivered_at else None,
        cancelled_at=ensure_utc(order.cancelled_at) if order.cancelled_at else None,
        cancel_reason=order.cancel_reason,
        updated_at=ensure_utc(order.updated_at),
        timeline=build_timeline(order),
    )


def preview_order(
    session: Session,
    user: User,
    *,
    delivery_address: str | None,
    acknowledge_budget_overage: bool,
    settings: Settings,
    now: datetime | None = None,
) -> OrderPreviewResponse:
    """Validate cart, calculate authoritative totals/ETA, and issue confirmation ID."""
    current_now = ensure_utc(now) if now is not None else utcnow()
    (
        _cart,
        restaurant,
        rest_status,
        enriched_items,
        item_count,
        subtotal,
        delivery_fee,
        tax,
        total,
    ) = _load_validated_cart_state(session, user, settings=settings, now=current_now)

    resolved_address = _resolve_delivery_address(
        requested_address=delivery_address, user=user
    )
    coords = resolve_delivery_coords(
        profile_lat=user.delivery_lat,
        profile_lng=user.delivery_lng,
        fallback_city=restaurant.city,
    )
    agg_prep = aggregate_prep_minutes(
        [dish.prep_minutes for _, dish, _, _, _ in enriched_items],
        mode=settings.prep_aggregation,
    )
    eta = calculate_eta(
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        prep_minutes=agg_prep,
        delivery_coords=coords,
        avg_speed_kmh=settings.avg_speed_kmh,
        handoff_buffer_minutes=settings.handoff_buffer_minutes,
    )

    warnings: list[str] = []
    over_budget = user.max_budget is not None and total > user.max_budget
    budget_ack_required = over_budget and not acknowledge_budget_overage
    budget_acknowledged = over_budget and acknowledge_budget_overage

    if over_budget:
        warnings.append(
            f"Order total (₹{total}) exceeds your saved budget of ₹{user.max_budget}. "
            "Explicit acknowledgement is required before a confirmation ID can be issued."
        )

    requires_high_value = total > settings.high_value_threshold_inr
    if requires_high_value:
        warnings.append(
            f"Order total (₹{total}) exceeds ₹{settings.high_value_threshold_inr}. "
            "Additional explicit confirmation (confirm_high_value=true) is required to place this order."
        )

    if eta.note:
        warnings.append(eta.note)

    confirmation_id: str | None = None
    expires_at: datetime | None = None

    if not budget_ack_required:
        # Invalidate any earlier pending confirmation tokens for this user.
        session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == user.id,
                OrderConfirmation.status == "pending",
            )
            .values(status="invalidated")
        )

        snapshot_hash = _compute_cart_snapshot_hash(
            user_id=user.id,
            restaurant_id=restaurant.id,
            items=[
                (dish.id, item.quantity, unit_price)
                for item, dish, _, unit_price, _ in enriched_items
            ],
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            tax=tax,
            total=total,
            delivery_address=resolved_address,
        )
        confirmation_id = f"cnf_{secrets.token_urlsafe(24)}"
        expires_at = current_now + timedelta(seconds=settings.confirmation_ttl_seconds)

        session.add(
            OrderConfirmation(
                confirmation_id=confirmation_id,
                user_id=user.id,
                restaurant_id=restaurant.id,
                cart_snapshot_hash=snapshot_hash,
                subtotal=subtotal,
                delivery_fee=delivery_fee,
                tax=tax,
                total=total,
                delivery_address=resolved_address,
                eta_minutes=eta.total_eta_minutes or 0,
                requires_high_value_ack=requires_high_value,
                status="pending",
                expires_at=expires_at,
            )
        )
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.preview",
            outcome="allow",
            metadata={
                "restaurant_id": restaurant.id,
                "total": total,
                "over_budget": over_budget,
                "requires_high_value": requires_high_value,
            },
        )
        session.commit()
    else:
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.preview",
            outcome="warn",
            reason="BUDGET_ACK_REQUIRED",
            metadata={
                "restaurant_id": restaurant.id,
                "total": total,
                "budget_limit": user.max_budget,
            },
        )
        session.commit()

    preview_items = [
        OrderPreviewItemResponse(
            dish_id=dish.id,
            name=dish.name,
            quantity=item.quantity,
            unit_price=unit_price,
            item_subtotal=line_total,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=allergens,
            prep_minutes=dish.prep_minutes,
        )
        for item, dish, allergens, unit_price, line_total in enriched_items
    ]

    return OrderPreviewResponse(
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        restaurant=CartRestaurantSummary(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            open_hours=restaurant.open_hours,
            is_open=rest_status.is_open,
            is_orderable_now=rest_status.is_orderable_now,
        ),
        items=preview_items,
        item_count=item_count,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        currency="INR",
        distance_km=eta.distance_km,
        prep_minutes=eta.prep_minutes,
        travel_minutes=eta.travel_minutes,
        eta_minutes=eta.total_eta_minutes,
        coords_source=eta.coords_source,
        delivery_address=resolved_address,
        budget_limit=user.max_budget,
        over_budget=over_budget,
        budget_acknowledgement_required=budget_ack_required,
        budget_acknowledged=budget_acknowledged,
        requires_high_value_confirm=requires_high_value,
        high_value_threshold_inr=settings.high_value_threshold_inr,
        warnings=warnings,
    )


def place_order(
    session: Session,
    user: User,
    *,
    confirmation_id: str,
    confirm_high_value: bool,
    idempotency_key: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> OrderResponse:
    """Atomically validate confirmation ID, create order + snapshots, and clear cart."""
    current_now = ensure_utc(now) if now is not None else utcnow()

    # Optional caller idempotency support (owner-scoped).
    if idempotency_key:
        existing_order = session.scalar(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.restaurant))
            .where(
                Order.idempotency_key == idempotency_key,
                Order.user_id == user.id,
            )
        )
        if existing_order is not None:
            advance_order_lifecycle(
                session, existing_order, settings=settings, now=current_now
            )
            return _serialize_order(existing_order)

    # Row-level lock on PostgreSQL; SQLite safely ignores FOR UPDATE and serializes writes.
    conf_stmt = select(OrderConfirmation).where(
        OrderConfirmation.confirmation_id == confirmation_id
    )
    if session.bind is not None and session.bind.dialect.name != "sqlite":
        conf_stmt = conf_stmt.with_for_update()

    confirmation = session.scalar(conf_stmt)
    if confirmation is None or confirmation.user_id != user.id:
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.place",
            outcome="block",
            reason="CONFIRMATION_INVALID",
        )
        session.commit()
        raise OrderServiceError(
            error_code="CONFIRMATION_INVALID",
            message="Invalid or unauthorized confirmation ID.",
            http_status=400,
        )

    if confirmation.status == "consumed":
        raise OrderServiceError(
            error_code="CONFIRMATION_ALREADY_USED",
            message="This confirmation ID has already been used.",
            http_status=409,
        )
    if confirmation.status == "invalidated":
        # Two causes, told apart without extra columns: a newer preview issued another
        # confirmation (CONFIRMATION_INVALID), or the cart changed after this preview
        # (CART_CHANGED, the same code the snapshot-hash check below returns).
        newer_preview_exists = (
            session.scalar(
                select(OrderConfirmation.confirmation_id)
                .where(
                    OrderConfirmation.user_id == user.id,
                    OrderConfirmation.created_at > confirmation.created_at,
                )
                .limit(1)
            )
            is not None
        )
        if newer_preview_exists:
            raise OrderServiceError(
                error_code="CONFIRMATION_INVALID",
                message="This confirmation ID has been invalidated by a newer preview.",
                http_status=409,
            )
        raise OrderServiceError(
            error_code="CART_CHANGED",
            message="Your cart changed after this preview. Please preview your order again.",
            http_status=409,
        )
    if (
        confirmation.status == "expired"
        or ensure_utc(confirmation.expires_at) <= current_now
    ):
        if confirmation.status == "pending":
            confirmation.status = "expired"
            session.commit()
        raise OrderServiceError(
            error_code="CONFIRMATION_EXPIRED",
            message="This confirmation ID has expired. Please preview your order again.",
            http_status=400,
        )

    # Re-load cart, re-run ALL safety & availability guardrails, recalculate totals.
    try:
        (
            cart,
            restaurant,
            _rest_status,
            enriched_items,
            _item_count,
            subtotal,
            delivery_fee,
            tax,
            total,
        ) = _load_validated_cart_state(
            session, user, settings=settings, now=current_now
        )
    except (OrderServiceError, GuardrailViolation) as exc:
        reason = exc.error_code
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.place",
            outcome="block",
            reason=reason,
        )
        session.commit()
        raise

    current_hash = _compute_cart_snapshot_hash(
        user_id=user.id,
        restaurant_id=restaurant.id,
        items=[
            (dish.id, item.quantity, unit_price)
            for item, dish, _, unit_price, _ in enriched_items
        ],
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        delivery_address=confirmation.delivery_address,
    )
    if (
        current_hash != confirmation.cart_snapshot_hash
        or restaurant.id != confirmation.restaurant_id
    ):
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.place",
            outcome="block",
            reason="CART_CHANGED",
        )
        session.commit()
        raise OrderServiceError(
            error_code="CART_CHANGED",
            message="Your cart or item prices changed after preview. Please preview your order again.",
            http_status=409,
        )

    if total > settings.high_value_threshold_inr and not confirm_high_value:
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.place",
            outcome="block",
            reason="HIGH_VALUE_CONFIRM_REQUIRED",
            metadata={"total": total, "threshold": settings.high_value_threshold_inr},
        )
        session.commit()
        raise OrderServiceError(
            error_code="HIGH_VALUE_CONFIRM_REQUIRED",
            message=(
                f"Orders above ₹{settings.high_value_threshold_inr} require explicit "
                "high-value confirmation (confirm_high_value=true)."
            ),
            http_status=400,
            details={
                "total": total,
                "threshold_inr": settings.high_value_threshold_inr,
            },
        )

    # Atomic single-use claim INSIDE the same transaction as order insert + cart clear.
    claim_result = session.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.confirmation_id == confirmation_id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.status == "pending",
            OrderConfirmation.expires_at > current_now,
        )
        .values(status="consumed", consumed_at=current_now)
        .execution_options(synchronize_session=False)
    )
    if claim_result.rowcount != 1:
        session.rollback()
        raise OrderServiceError(
            error_code="CONFIRMATION_ALREADY_USED",
            message="This confirmation ID is no longer available.",
            http_status=409,
        )

    coords = resolve_delivery_coords(
        profile_lat=user.delivery_lat,
        profile_lng=user.delivery_lng,
        fallback_city=restaurant.city,
    )
    agg_prep = aggregate_prep_minutes(
        [dish.prep_minutes for _, dish, _, _, _ in enriched_items],
        mode=settings.prep_aggregation,
    )
    eta = calculate_eta(
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        prep_minutes=agg_prep,
        delivery_coords=coords,
        avg_speed_kmh=settings.avg_speed_kmh,
        handoff_buffer_minutes=settings.handoff_buffer_minutes,
    )

    order_id = f"ORD-{secrets.token_hex(6).upper()}"
    order = Order(
        id=order_id,
        user_id=user.id,
        restaurant_id=restaurant.id,
        status="PLACED",
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax=tax,
        total=total,
        distance_km=eta.distance_km if eta.distance_km is not None else 0.0,
        eta_minutes=eta.total_eta_minutes if eta.total_eta_minutes is not None else (agg_prep or 0),
        delivery_address=confirmation.delivery_address,
        delivery_lat=coords.lat if coords.lat is not None else restaurant.lat,
        delivery_lng=coords.lng if coords.lng is not None else restaurant.lng,
        idempotency_key=idempotency_key,
        placed_at=current_now,
        updated_at=current_now,
    )
    try:
        session.add(order)
        session.flush()

        for item, dish, _allergens, unit_price, line_total in enriched_items:
            session.add(
                OrderItem(
                    order_id=order.id,
                    dish_id=dish.id,
                    dish_name_snapshot=dish.name,
                    unit_price_snapshot=unit_price,
                    quantity=item.quantity,
                    line_total=line_total,
                )
            )

        session.execute(
            update(OrderConfirmation)
            .where(OrderConfirmation.confirmation_id == confirmation_id)
            .values(order_id=order.id)
            .execution_options(synchronize_session=False)
        )
        session.execute(
            delete(CartItem)
            .where(CartItem.cart_id == cart.id)
            .execution_options(synchronize_session=False)
        )
        cart.restaurant_id = None

        _record_order_audit(
            session,
            user_id=user.id,
            action="order.place",
            outcome="allow",
            metadata={"order_id": order.id, "total": total},
        )
        session.commit()
    except Exception:
        session.rollback()
        raise

    created = _load_order_with_relations(session, order_id, user.id)
    return _serialize_order(created)


def list_orders(
    session: Session,
    user: User,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> OrderListResponse:
    """List all orders belonging strictly to the authenticated user."""
    orders = session.scalars(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.restaurant))
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc(), Order.id.desc())
    ).all()

    results = []
    for order in orders:
        advance_order_lifecycle(session, order, settings=settings, now=now)
        results.append(_serialize_order(order))
    return OrderListResponse(items=results, total=len(results))


def get_order(
    session: Session,
    user: User,
    order_id: str,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> OrderResponse:
    """Track one order owned strictly by the authenticated user."""
    order = _load_order_with_relations(session, order_id, user.id)
    advance_order_lifecycle(session, order, settings=settings, now=now)
    return _serialize_order(order)


def _raise_not_cancellable(session: Session, user: User, order: Order, action: str) -> None:
    _record_order_audit(
        session,
        user_id=user.id,
        action=action,
        outcome="block",
        reason="NOT_CANCELLABLE",
        metadata={"order_id": order.id, "status": order.status},
    )
    session.commit()
    latest_snapshot = _serialize_order(order).model_dump(mode="json")
    raise OrderServiceError(
        error_code="NOT_CANCELLABLE",
        message=f"Order cannot be cancelled while in status '{order.status}'.",
        http_status=409,
        details={"order_id": order.id, "status": order.status, "order": latest_snapshot},
    )


def issue_cancellation_consent(
    session: Session,
    user: User,
    order_id: str,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> CancellationConsentResponse:
    """Issue a short-lived, single-use token for cancelling one of the caller's orders.

    Call this only after the user has explicitly agreed to cancel. Any earlier pending
    token for the same user and order is invalidated, so at most one is usable.
    No token is issued for another user's order (404) or an uncancellable order (409).
    """
    current_now = ensure_utc(now) if now is not None else utcnow()
    order = _load_order_with_relations(session, order_id, user.id)
    advance_order_lifecycle(session, order, settings=settings, now=current_now)
    if order.status not in CANCELLABLE_STATES:
        _raise_not_cancellable(session, user, order, "order.cancel_consent")

    session.execute(
        update(OrderCancellationConsent)
        .where(
            OrderCancellationConsent.user_id == user.id,
            OrderCancellationConsent.order_id == order.id,
            OrderCancellationConsent.status == "pending",
        )
        .values(status="invalidated")
        .execution_options(synchronize_session=False)
    )
    token = f"cxl_{secrets.token_urlsafe(24)}"
    ttl = settings.cancellation_consent_ttl_seconds
    expires_at = current_now + timedelta(seconds=ttl)
    session.add(
        OrderCancellationConsent(
            token=token,
            user_id=user.id,
            order_id=order.id,
            status="pending",
            expires_at=expires_at,
            created_at=current_now,
        )
    )
    _record_order_audit(
        session,
        user_id=user.id,
        action="order.cancel_consent",
        outcome="allow",
        metadata={"order_id": order.id},
    )
    session.commit()
    return CancellationConsentResponse(
        cancellation_token=token,
        order_id=order.id,
        order_status=order.status,
        expires_at=expires_at,
        expires_in_seconds=ttl,
        message=(
            f"Cancellation of {order.id} is NOT done yet. Submit this single-use token to "
            f"cancel it within {ttl} seconds."
        ),
    )


def cancel_order(
    session: Session,
    user: User,
    order_id: str,
    *,
    cancellation_token: str | None,
    reason: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> OrderResponse:
    """Atomically cancel an owner's order in PLACED, ACCEPTED or PREPARING.

    Requires a valid cancellation token from ``issue_cancellation_consent`` that is
    bound to this user and this exact order, unexpired and unused. The token is
    consumed in the same transaction as the status change.
    """
    current_now = ensure_utc(now) if now is not None else utcnow()
    order = _load_order_with_relations(session, order_id, user.id)
    advance_order_lifecycle(session, order, settings=settings, now=current_now)

    def _block(code: str, message: str, http_status: int) -> OrderServiceError:
        _record_order_audit(
            session,
            user_id=user.id,
            action="order.cancel",
            outcome="block",
            reason=code,
            metadata={"order_id": order.id},
        )
        session.commit()
        return OrderServiceError(
            error_code=code,
            message=message,
            http_status=http_status,
            details={"order_id": order.id, "status": order.status, "cancelled": False},
        )

    # An order that can no longer be cancelled is reported as such first: nothing
    # changes, and the caller gets the authoritative snapshot to explain why.
    if order.status not in CANCELLABLE_STATES:
        _raise_not_cancellable(session, user, order, "order.cancel")

    cleaned_token = (cancellation_token or "").strip()
    if not cleaned_token:
        raise _block(
            "CANCELLATION_CONFIRMATION_REQUIRED",
            f"Order {order.id} was NOT cancelled. Cancelling needs the user's explicit "
            "consent: after the user agrees, request a cancellation token "
            f"(POST /api/orders/{order.id}/cancel-consent, or cancel_order with "
            "request_consent_token=true) and submit it with this request.",
            428,
        )

    consent = session.scalar(
        select(OrderCancellationConsent).where(OrderCancellationConsent.token == cleaned_token)
    )
    if consent is None or consent.user_id != user.id:
        raise _block("CANCELLATION_TOKEN_INVALID", "Invalid or unauthorized cancellation token.", 403)
    if consent.order_id != order.id:
        raise _block(
            "CANCELLATION_TOKEN_WRONG_ORDER",
            "This cancellation token was issued for a different order.",
            403,
        )
    if consent.status == "consumed":
        raise _block("CANCELLATION_TOKEN_ALREADY_USED", "This cancellation token has already been used.", 409)
    if consent.status == "invalidated":
        raise _block(
            "CANCELLATION_TOKEN_INVALID",
            "This cancellation token was replaced by a newer one.",
            409,
        )
    if consent.status == "expired" or ensure_utc(consent.expires_at) <= current_now:
        if consent.status == "pending":
            consent.status = "expired"
        raise _block(
            "CANCELLATION_TOKEN_EXPIRED",
            "This cancellation token has expired. Ask the user again before requesting a new one.",
            410,
        )

    # Single-use claim and status change in one transaction; any failure rolls both back.
    claim = session.execute(
        update(OrderCancellationConsent)
        .where(
            OrderCancellationConsent.token == cleaned_token,
            OrderCancellationConsent.user_id == user.id,
            OrderCancellationConsent.order_id == order.id,
            OrderCancellationConsent.status == "pending",
            OrderCancellationConsent.expires_at > current_now,
        )
        .values(status="consumed", consumed_at=current_now)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        session.rollback()
        raise OrderServiceError(
            error_code="CANCELLATION_TOKEN_ALREADY_USED",
            message="This cancellation token is no longer available.",
            http_status=409,
            details={"order_id": order_id, "cancelled": False},
        )

    cleaned_reason = reason.strip() if reason and reason.strip() else None
    result = session.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.user_id == user.id,
            Order.status.in_(tuple(CANCELLABLE_STATES)),
        )
        .values(
            status="CANCELLED",
            cancelled_at=current_now,
            cancel_reason=cleaned_reason,
            updated_at=current_now,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        session.rollback()
        refreshed = _load_order_with_relations(session, order_id, user.id)
        latest_snapshot = _serialize_order(refreshed).model_dump(mode="json")
        raise OrderServiceError(
            error_code="NOT_CANCELLABLE",
            message=f"Order cannot be cancelled while in status '{refreshed.status}'.",
            http_status=409,
            details={
                "order_id": refreshed.id,
                "status": refreshed.status,
                "order": latest_snapshot,
            },
        )

    _record_order_audit(
        session,
        user_id=user.id,
        action="order.cancel",
        outcome="allow",
        metadata={"order_id": order.id},
    )
    session.commit()
    cancelled = _load_order_with_relations(session, order_id, user.id)
    return _serialize_order(cancelled)
