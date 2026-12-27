"""Pydantic v2 request and response schemas for order preview, placement, tracking, and cancellation (T07)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.cart_schemas import CartRestaurantSummary


class OrderPreviewRequest(BaseModel):
    """Request body for ``POST /api/orders/preview``.

    ``extra="forbid"`` rejects client-supplied prices, totals, user IDs, or
    override flags.
    """

    model_config = ConfigDict(extra="forbid")

    delivery_address: str | None = Field(default=None, max_length=300)
    acknowledge_budget_overage: bool = False


class PlaceOrderRequest(BaseModel):
    """Request body for ``POST /api/orders``."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=64)
    confirm_high_value: bool = False
    idempotency_key: str | None = Field(default=None, max_length=64)


class CancelOrderRequest(BaseModel):
    """Optional request body for ``POST /api/orders/{order_id}/cancel``."""

    model_config = ConfigDict(extra="forbid")

    # Required by the service: a token from POST /api/orders/{order_id}/cancel-consent.
    # Optional here only so a missing token returns a structured
    # CANCELLATION_CONFIRMATION_REQUIRED error instead of a generic validation error.
    cancellation_token: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=300)


class CancellationConsentResponse(BaseModel):
    """Single-use token bound to the caller and one order; required to cancel it."""

    cancellation_token: str
    order_id: str
    order_status: str
    expires_at: datetime
    expires_in_seconds: int
    message: str


class OrderPreviewItemResponse(BaseModel):
    """One authoritative dish line item returned in an order preview."""

    dish_id: str
    name: str
    quantity: int
    unit_price: int
    item_subtotal: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    prep_minutes: int


class OrderPreviewResponse(BaseModel):
    """Authoritative preview response including confirmation ID when issuable."""

    confirmation_id: str | None = None
    expires_at: datetime | None = None
    restaurant: CartRestaurantSummary
    items: list[OrderPreviewItemResponse]
    item_count: int
    subtotal: int
    delivery_fee: int
    tax: int
    total: int
    currency: str = "INR"
    distance_km: float | None = None
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    eta_minutes: int | None = None
    coords_source: str
    delivery_address: str
    budget_limit: int | None = None
    over_budget: bool
    budget_acknowledgement_required: bool
    budget_acknowledged: bool
    requires_high_value_confirm: bool
    high_value_threshold_inr: int
    warnings: list[str] = Field(default_factory=list)


class OrderItemResponse(BaseModel):
    """Immutable dish snapshot stored with a placed order."""

    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    item_subtotal: int


class OrderStageEvent(BaseModel):
    """Single stage entry in an order's lifecycle timeline."""

    stage: str
    completed: bool
    timestamp: datetime | None = None


class OrderResponse(BaseModel):
    """Full public view of an authenticated user's order."""

    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemResponse]
    item_count: int
    subtotal: int
    delivery_fee: int
    tax: int
    total: int
    currency: str = "INR"
    distance_km: float
    eta_minutes: int
    delivery_address: str
    placed_at: datetime
    accepted_at: datetime | None = None
    preparing_at: datetime | None = None
    out_for_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    updated_at: datetime
    timeline: list[OrderStageEvent]


class OrderListResponse(BaseModel):
    """List of orders belonging strictly to the authenticated user."""

    items: list[OrderResponse]
    total: int
