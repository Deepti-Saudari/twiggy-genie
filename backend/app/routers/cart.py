"""Authenticated cart API endpoints (T06)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.cart_schemas import (
    AddCartItemRequest,
    CartResponse,
    UpdateCartItemRequest,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import get_current_user
from backend.app.models import User
from backend.app.services.cart import (
    CartNotFoundError,
    add_cart_item,
    clear_cart,
    get_cart,
    remove_cart_item,
    update_cart_item,
)
from backend.app.services.guards import GuardrailViolation

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartResponse)
def view_cart(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    """Return the authenticated user's cart with authoritative backend totals."""
    return get_cart(session, current_user, settings=get_settings())


@router.post("/items", response_model=CartResponse, status_code=status.HTTP_200_OK)
def add_item(
    payload: AddCartItemRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    """Add or consolidate a dish after enforcing dietary, allergen, and open checks."""
    try:
        return add_cart_item(
            session,
            current_user,
            dish_id=payload.dish_id,
            quantity=payload.quantity,
            replace_cart=payload.replace_cart,
            mode=payload.mode,
            replace_dish_id=payload.replace_dish_id,
            settings=get_settings(),
        )
    except CartNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except GuardrailViolation as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc


@router.patch("/items/{item_id}", response_model=CartResponse)
def patch_item(
    item_id: str,
    payload: UpdateCartItemRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    """Update quantity for an item belonging strictly to the authenticated user."""
    try:
        return update_cart_item(
            session,
            current_user,
            item_id=item_id,
            quantity=payload.quantity,
            settings=get_settings(),
        )
    except CartNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except GuardrailViolation as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_payload(),
        ) from exc


@router.delete("/items/{item_id}", response_model=CartResponse)
def delete_item(
    item_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    """Remove an item belonging strictly to the authenticated user."""
    try:
        return remove_cart_item(
            session,
            current_user,
            item_id=item_id,
            settings=get_settings(),
        )
    except CartNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.delete("", response_model=CartResponse)
def empty_cart(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    """Clear all items from the authenticated user's cart."""
    return clear_cart(session, current_user, settings=get_settings())
