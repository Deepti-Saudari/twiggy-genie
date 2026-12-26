"""Pydantic v2 response schemas for restaurant, menu, and dish catalog APIs (T05)."""

from __future__ import annotations

from pydantic import BaseModel


class LocationInfo(BaseModel):
    """Geographic location of a restaurant."""

    city: str
    lat: float
    lng: float


class ETADetail(BaseModel):
    """Delivery ETA separating preparation time, travel time, and total estimate."""

    prep_minutes: int | None
    travel_minutes: int | None
    total_eta_minutes: int | None
    distance_km: float | None
    coords_source: str
    note: str | None = None


class AvailabilityStatus(BaseModel):
    """Restaurant opening-hours and orderability status."""

    is_open: bool
    open_hours: str
    within_open_hours: bool | None
    is_orderable_now: bool
    status_reason: str | None = None
    timezone: str
    checked_at_local: str


class DishBriefResponse(BaseModel):
    """Compact dish preview attached to restaurant search results."""

    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_minutes: int
    rating: float


class RestaurantSummaryResponse(BaseModel):
    """Public restaurant representation returned in search results."""

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    price_band: int
    location: LocationInfo
    availability: AvailabilityStatus
    delivery_eta: ETADetail
    has_veg_options: bool
    matching_dish_count: int | None = None
    top_matching_dishes: list[DishBriefResponse] = []


class RestaurantDetailResponse(BaseModel):
    """Detailed public view of a single restaurant."""

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    price_band: int
    location: LocationInfo
    availability: AvailabilityStatus
    delivery_eta: ETADetail
    dish_count: int
    min_dish_price: int | None
    max_dish_price: int | None
    has_veg_options: bool


class RestaurantSearchResponse(BaseModel):
    """Paginated restaurant search response."""

    items: list[RestaurantSummaryResponse]
    total: int
    limit: int
    offset: int
    has_more: bool


class DishResponse(BaseModel):
    """Public dish record preserving original ID and structured allergen list."""

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    is_safe_for_user: bool | None = None
    safety_blocks: list[str] = []


class DishDetailResponse(BaseModel):
    """Detailed view of one dish including restaurant context and ETA breakdown."""

    id: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    is_safe_for_user: bool | None = None
    safety_blocks: list[str] = []
    restaurant_availability: AvailabilityStatus
    delivery_eta: ETADetail


class RestaurantMenuResponse(BaseModel):
    """Paginated menu response for a single restaurant."""

    restaurant: RestaurantSummaryResponse
    items: list[DishResponse]
    total: int
    limit: int
    offset: int
    has_more: bool
