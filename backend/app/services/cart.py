"""Transactional cart management service with hard server-side guardrails (T06).

Monetary calculations use ``Decimal`` over integer database prices so currency
totals never suffer binary floating-point rounding errors. No delivery fees,
taxes, payments, or order placement logic live here (deferred to T07).
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from backend.app.cart_schemas import (
    MAX_CART_ITEM_QUANTITY,
    CartItemResponse,
    CartResponse,
    CartRestaurantSummary,
)
from backend.app.config import Settings
from backend.app.models import AuditLog, Cart, CartItem, Dish, Restaurant, User
from backend.app.security import ensure_utc
from backend.app.services.guards import (
    GuardrailViolation,
    enforce_dish_allowed_for_user,
    enforce_restaurant_orderable,
)
from backend.app.services.hours import evaluate_restaurant_status


class CartNotFoundError(Exception):
    """Raised when a referenced dish or user-owned cart item does not exist."""


def _record_cart_audit(
    session: Session,
    *,
    user_id: str,
    action: str,
    outcome: str,
    reason: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Persist a redacted audit record for cart security/guardrail decisions."""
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


def _load_user_cart(session: Session, user_id: str) -> Cart | None:
    stmt = (
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items)
            .selectinload(CartItem.dish)
            .selectinload(Dish.allergen_links),
        )
        .where(Cart.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return session.scalar(stmt)


def _load_dish_with_context(session: Session, dish_id: str) -> Dish:
    stmt = (
        select(Dish)
        .options(
            selectinload(Dish.restaurant),
            selectinload(Dish.allergen_links),
        )
        .where(Dish.id == dish_id)
    )
    dish = session.scalar(stmt)
    if dish is None:
        raise CartNotFoundError(f"Dish {dish_id!r} not found.")
    return dish


def _serialize_cart(
    cart: Cart | None,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    if cart is None or not cart.items:
        return CartResponse(
            cart_id=cart.id if cart is not None else None,
            restaurant=None,
            items=[],
            item_count=0,
            subtotal=0,
            currency="INR",
            updated_at=ensure_utc(cart.updated_at) if cart is not None else None,
        )

    restaurant_summary: CartRestaurantSummary | None = None
    if cart.restaurant is not None:
        rest = cart.restaurant
        status = evaluate_restaurant_status(
            is_open=rest.is_open,
            open_hours=rest.open_hours,
            tz_name=settings.clock_tz,
            enforce_open_hours=settings.enforce_open_hours,
            now=now,
        )
        restaurant_summary = CartRestaurantSummary(
            id=rest.id,
            name=rest.name,
            city=rest.city,
            cuisine=rest.cuisine,
            open_hours=rest.open_hours,
            is_open=status.is_open,
            is_orderable_now=status.is_orderable_now,
        )

    items: list[CartItemResponse] = []
    subtotal_dec = Decimal("0")
    total_count = 0

    for item in sorted(cart.items, key=lambda row: row.dish_id):
        dish = item.dish
        unit_price_dec = Decimal(dish.price)
        line_total_dec = unit_price_dec * Decimal(item.quantity)
        subtotal_dec += line_total_dec
        total_count += item.quantity
        allergen_codes = sorted(link.allergen_code for link in dish.allergen_links)
        items.append(
            CartItemResponse(
                item_id=item.id,
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=allergen_codes,
                quantity=item.quantity,
                unit_price=int(unit_price_dec),
                item_subtotal=int(line_total_dec),
                prep_minutes=dish.prep_minutes,
            )
        )

    return CartResponse(
        cart_id=cart.id,
        restaurant=restaurant_summary,
        items=items,
        item_count=total_count,
        subtotal=int(subtotal_dec),
        currency="INR",
        updated_at=ensure_utc(cart.updated_at),
    )


def get_cart(
    session: Session,
    user: User,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    """Return the authenticated user's cart (empty snapshot if none exists yet)."""
    cart = _load_user_cart(session, user.id)
    return _serialize_cart(cart, settings=settings, now=now)


def add_cart_item(
    session: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int,
    replace_cart: bool,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    """Validate guardrails and atomically add or consolidate a dish in the user's cart."""
    if quantity < 1 or quantity > MAX_CART_ITEM_QUANTITY:
        raise GuardrailViolation(
            error_code="INVALID_QUANTITY",
            message=f"Quantity must be between 1 and {MAX_CART_ITEM_QUANTITY}.",
            http_status=422,
            details={"max_quantity": MAX_CART_ITEM_QUANTITY},
        )

    dish = _load_dish_with_context(session, dish_id)
    restaurant: Restaurant = dish.restaurant
    dish_allergens = [link.allergen_code for link in dish.allergen_links]

    # Run all safety & availability guardrails BEFORE mutating any cart state.
    try:
        enforce_restaurant_orderable(restaurant, settings=settings, now=now)
        enforce_dish_allowed_for_user(
            user=user,
            dish=dish,
            dish_allergens=dish_allergens,
        )
    except GuardrailViolation as exc:
        _record_cart_audit(
            session,
            user_id=user.id,
            action="cart.add",
            outcome="block",
            reason=exc.error_code,
            metadata={"dish_id": dish.id, "restaurant_id": restaurant.id},
        )
        session.commit()
        raise

    cart = _load_user_cart(session, user.id)
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=restaurant.id)
        session.add(cart)
        session.flush()
    else:
        has_existing_items = bool(cart.items)
        if (
            has_existing_items
            and cart.restaurant_id is not None
            and cart.restaurant_id != restaurant.id
        ):
            if not replace_cart:
                _record_cart_audit(
                    session,
                    user_id=user.id,
                    action="cart.add",
                    outcome="block",
                    reason="RESTAURANT_CONFLICT",
                    metadata={
                        "cart_restaurant_id": cart.restaurant_id,
                        "dish_restaurant_id": restaurant.id,
                        "dish_id": dish.id,
                    },
                )
                session.commit()
                raise GuardrailViolation(
                    error_code="RESTAURANT_CONFLICT",
                    message=(
                        "Your cart already contains items from another restaurant. "
                        "Clear your cart or pass replace_cart=true to switch restaurants."
                    ),
                    http_status=409,
                    details={
                        "current_restaurant_id": cart.restaurant_id,
                        "requested_restaurant_id": restaurant.id,
                    },
                )
            # Clear previous restaurant items inside the same atomic transaction.
            session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
            session.flush()
            cart.restaurant_id = restaurant.id
        elif not has_existing_items:
            cart.restaurant_id = restaurant.id

    existing_item = session.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish.id,
        )
    )
    if existing_item is not None:
        new_quantity = existing_item.quantity + quantity
        if new_quantity > MAX_CART_ITEM_QUANTITY:
            session.rollback()
            raise GuardrailViolation(
                error_code="QUANTITY_LIMIT_EXCEEDED",
                message=(
                    f"Adding {quantity} would exceed the maximum quantity of "
                    f"{MAX_CART_ITEM_QUANTITY} for '{dish.name}'."
                ),
                http_status=422,
                details={
                    "dish_id": dish.id,
                    "current_quantity": existing_item.quantity,
                    "max_quantity": MAX_CART_ITEM_QUANTITY,
                },
            )
        existing_item.quantity = new_quantity
    else:
        session.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))

    _record_cart_audit(
        session,
        user_id=user.id,
        action="cart.add",
        outcome="allow",
        metadata={
            "dish_id": dish.id,
            "restaurant_id": restaurant.id,
            "quantity_added": quantity,
        },
    )
    session.commit()
    refreshed = _load_user_cart(session, user.id)
    return _serialize_cart(refreshed, settings=settings, now=now)


def update_cart_item(
    session: Session,
    user: User,
    *,
    item_id: str,
    quantity: int,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    """Update quantity of a user-owned cart item after re-checking guardrails."""
    if quantity < 1 or quantity > MAX_CART_ITEM_QUANTITY:
        raise GuardrailViolation(
            error_code="INVALID_QUANTITY",
            message=f"Quantity must be between 1 and {MAX_CART_ITEM_QUANTITY}.",
            http_status=422,
            details={"max_quantity": MAX_CART_ITEM_QUANTITY},
        )

    cart = _load_user_cart(session, user.id)
    if cart is None:
        raise CartNotFoundError(f"Cart item {item_id!r} not found.")

    item = next((row for row in cart.items if row.id == item_id), None)
    if item is None:
        raise CartNotFoundError(f"Cart item {item_id!r} not found.")

    dish = item.dish
    restaurant = dish.restaurant
    dish_allergens = [link.allergen_code for link in dish.allergen_links]

    # Re-enforce guardrails in case user preferences or restaurant status changed.
    try:
        enforce_restaurant_orderable(restaurant, settings=settings, now=now)
        enforce_dish_allowed_for_user(
            user=user,
            dish=dish,
            dish_allergens=dish_allergens,
        )
    except GuardrailViolation as exc:
        _record_cart_audit(
            session,
            user_id=user.id,
            action="cart.update",
            outcome="block",
            reason=exc.error_code,
            metadata={"item_id": item.id, "dish_id": dish.id},
        )
        session.commit()
        raise

    item.quantity = quantity
    _record_cart_audit(
        session,
        user_id=user.id,
        action="cart.update",
        outcome="allow",
        metadata={"item_id": item.id, "dish_id": dish.id, "quantity": quantity},
    )
    session.commit()
    refreshed = _load_user_cart(session, user.id)
    return _serialize_cart(refreshed, settings=settings, now=now)


def remove_cart_item(
    session: Session,
    user: User,
    *,
    item_id: str,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    """Remove a single item from the authenticated user's cart."""
    cart = _load_user_cart(session, user.id)
    if cart is None:
        raise CartNotFoundError(f"Cart item {item_id!r} not found.")

    item = next((row for row in cart.items if row.id == item_id), None)
    if item is None:
        raise CartNotFoundError(f"Cart item {item_id!r} not found.")

    remaining_count = len(cart.items) - 1
    session.delete(item)
    if remaining_count == 0:
        cart.restaurant_id = None

    _record_cart_audit(
        session,
        user_id=user.id,
        action="cart.remove",
        outcome="allow",
        metadata={"item_id": item_id, "dish_id": item.dish_id},
    )
    session.commit()
    refreshed = _load_user_cart(session, user.id)
    return _serialize_cart(refreshed, settings=settings, now=now)


def clear_cart(
    session: Session,
    user: User,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> CartResponse:
    """Clear all items from the authenticated user's cart (idempotent)."""
    cart = _load_user_cart(session, user.id)
    if cart is None:
        return _serialize_cart(None, settings=settings, now=now)

    session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    _record_cart_audit(
        session,
        user_id=user.id,
        action="cart.clear",
        outcome="allow",
    )
    session.commit()
    refreshed = _load_user_cart(session, user.id)
    return _serialize_cart(refreshed, settings=settings, now=now)
