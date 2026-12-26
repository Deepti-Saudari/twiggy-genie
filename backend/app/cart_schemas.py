"""Pydantic v2 request and response schemas for cart endpoints (T06)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Matches CartItem CHECK constraint (quantity > 0 AND quantity <= 50).
MAX_CART_ITEM_QUANTITY = 50


class AddCartItemRequest(BaseModel):
    """Payload to add a dish to the authenticated user's cart.

    ``extra="forbid"`` rejects client-supplied ownership, price, total,
    dietary, or allergen override fields.
    """

    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=20)
    quantity: int = Field(default=1, ge=1, le=MAX_CART_ITEM_QUANTITY)
    replace_cart: bool = False
    mode: Literal["add", "set", "remove"] = "add"
    replace_dish_id: str | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("replace_dish_id")
    @classmethod
    def check_replace_dish_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("replace_dish_id must not be blank.")
        return cleaned

    @field_validator("dish_id")
    @classmethod
    def check_dish_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("dish_id must not be blank.")
        return cleaned


class UpdateCartItemRequest(BaseModel):
    """Payload to update an existing cart item's quantity."""

    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=MAX_CART_ITEM_QUANTITY)


class CartRestaurantSummary(BaseModel):
    """Minimal public restaurant details attached to a non-empty cart."""

    id: str
    name: str
    city: str
    cuisine: str
    open_hours: str
    is_open: bool
    is_orderable_now: bool


class CartItemResponse(BaseModel):
    """One consolidated dish entry inside the user's cart with DB-authoritative pricing."""

    item_id: str
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    quantity: int
    unit_price: int
    item_subtotal: int
    prep_minutes: int


class CartResponse(BaseModel):
    """Authoritative server-calculated cart snapshot (no fees/tax/checkout in T06)."""

    cart_id: str | None = None
    restaurant: CartRestaurantSummary | None = None
    items: list[CartItemResponse]
    item_count: int
    subtotal: int
    currency: str = "INR"
    updated_at: datetime | None = None
