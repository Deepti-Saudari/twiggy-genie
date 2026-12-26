"""FastAPI routes for restaurant search, restaurant details, menus, and dishes (T05)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.app.catalog_schemas import (
    DishDetailResponse,
    RestaurantDetailResponse,
    RestaurantMenuResponse,
    RestaurantSearchResponse,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import get_optional_current_user
from backend.app.models import User
from backend.app.schemas import normalize_allergens, normalize_diet
from backend.app.services.auth import UnknownAllergenError
from backend.app.services.catalog import (
    CatalogNotFoundError,
    MenuSearchParams,
    RestaurantSearchParams,
    get_dish_detail,
    get_restaurant_detail,
    get_restaurant_menu,
    search_restaurants,
)

router = APIRouter(prefix="/api", tags=["catalog"])


def _parse_allergen_query(raw_values: list[str] | None) -> tuple[str, ...]:
    """Support both repeated query params and comma-separated allergen lists."""
    if not raw_values:
        return ()
    parts: list[str] = []
    for entry in raw_values:
        for piece in entry.split(","):
            if piece.strip():
                parts.append(piece.strip())
    if not parts:
        return ()
    try:
        return tuple(normalize_allergens(parts))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


def _parse_diet_query(raw_diet: str | None) -> str | None:
    if raw_diet is None:
        return None
    try:
        return normalize_diet(raw_diet)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


def _validate_range(
    low: int | None,
    high: int | None,
    low_name: str,
    high_name: str,
) -> None:
    if low is not None and high is not None and low > high:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{low_name} ({low}) must be <= {high_name} ({high}).",
        )


def _validate_coord_pair(lat: float | None, lng: float | None) -> None:
    if (lat is None) != (lng is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Both delivery_lat and delivery_lng must be provided together.",
        )


@router.get("/restaurants", response_model=RestaurantSearchResponse)
def list_restaurants(
    q: str | None = Query(default=None, max_length=120),
    city: str | None = Query(default=None, max_length=80),
    cuisine: str | None = Query(default=None, max_length=80),
    veg_only: bool = Query(default=False),
    diet: str | None = Query(default=None),
    exclude_allergens: list[str] | None = Query(default=None),
    price_band: int | None = Query(default=None, ge=1, le=4),
    max_price_band: int | None = Query(default=None, ge=1, le=4),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    is_open: bool | None = Query(default=None),
    min_eta_minutes: int | None = Query(default=None, ge=0),
    max_eta_minutes: int | None = Query(default=None, ge=0),
    delivery_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    delivery_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    dish_q: str | None = Query(default=None, max_length=120),
    max_dish_price: int | None = Query(default=None, ge=1),
    spice_min: int | None = Query(default=None, ge=0, le=5),
    spice_max: int | None = Query(default=None, ge=0, le=5),
    jain_only: bool = Query(default=False),
    current_user: User | None = Depends(get_optional_current_user),
    session: Session = Depends(get_db),
) -> RestaurantSearchResponse:
    """Search and filter restaurants with stable pagination and ETA breakdown."""
    _validate_range(min_eta_minutes, max_eta_minutes, "min_eta_minutes", "max_eta_minutes")
    _validate_range(spice_min, spice_max, "spice_min", "spice_max")
    _validate_coord_pair(delivery_lat, delivery_lng)

    params = RestaurantSearchParams(
        dish_q=dish_q.strip() if dish_q and dish_q.strip() else None,
        max_dish_price=max_dish_price,
        spice_min=spice_min,
        spice_max=spice_max,
        jain_only=jain_only,
        q=q.strip() if q and q.strip() else None,
        city=city.strip() if city and city.strip() else None,
        cuisine=cuisine.strip() if cuisine and cuisine.strip() else None,
        veg_only=veg_only,
        diet=_parse_diet_query(diet),
        exclude_allergens=_parse_allergen_query(exclude_allergens),
        price_band=price_band,
        max_price_band=max_price_band,
        min_rating=min_rating,
        is_open=is_open,
        min_eta_minutes=min_eta_minutes,
        max_eta_minutes=max_eta_minutes,
        delivery_lat=delivery_lat,
        delivery_lng=delivery_lng,
        limit=limit,
        offset=offset,
    )
    try:
        return search_restaurants(
            session,
            params,
            settings=get_settings(),
            user=current_user,
        )
    except UnknownAllergenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("/restaurants/{restaurant_id}", response_model=RestaurantDetailResponse)
def retrieve_restaurant(
    restaurant_id: str,
    delivery_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    delivery_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    current_user: User | None = Depends(get_optional_current_user),
    session: Session = Depends(get_db),
) -> RestaurantDetailResponse:
    """Retrieve public details for one restaurant by its dataset ID."""
    _validate_coord_pair(delivery_lat, delivery_lng)
    try:
        return get_restaurant_detail(
            session,
            restaurant_id,
            settings=get_settings(),
            request_lat=delivery_lat,
            request_lng=delivery_lng,
            user=current_user,
        )
    except CatalogNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("/restaurants/{restaurant_id}/menu", response_model=RestaurantMenuResponse)
def retrieve_restaurant_menu(
    restaurant_id: str,
    q: str | None = Query(default=None, max_length=120),
    veg_type: Literal["veg", "egg", "nonveg"] | None = Query(default=None),
    diet: str | None = Query(default=None),
    jain_only: bool = Query(default=False),
    exclude_allergens: list[str] | None = Query(default=None),
    spice_min: int | None = Query(default=None, ge=0, le=5),
    spice_max: int | None = Query(default=None, ge=0, le=5),
    min_price: int | None = Query(default=None, ge=0),
    max_price: int | None = Query(default=None, ge=0),
    safe_only: bool = Query(default=False),
    delivery_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    delivery_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User | None = Depends(get_optional_current_user),
    session: Session = Depends(get_db),
) -> RestaurantMenuResponse:
    """Retrieve a restaurant's paginated menu with dish filters and allergen details."""
    _validate_range(spice_min, spice_max, "spice_min", "spice_max")
    _validate_range(min_price, max_price, "min_price", "max_price")
    _validate_coord_pair(delivery_lat, delivery_lng)

    params = MenuSearchParams(
        q=q.strip() if q and q.strip() else None,
        veg_type=veg_type,
        diet=_parse_diet_query(diet),
        jain_only=jain_only,
        exclude_allergens=_parse_allergen_query(exclude_allergens),
        spice_min=spice_min,
        spice_max=spice_max,
        min_price=min_price,
        max_price=max_price,
        safe_only=safe_only,
        delivery_lat=delivery_lat,
        delivery_lng=delivery_lng,
        limit=limit,
        offset=offset,
    )
    try:
        return get_restaurant_menu(
            session,
            restaurant_id,
            params,
            settings=get_settings(),
            user=current_user,
        )
    except CatalogNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UnknownAllergenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("/dishes/{dish_id}", response_model=DishDetailResponse)
def retrieve_dish(
    dish_id: str,
    delivery_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    delivery_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    current_user: User | None = Depends(get_optional_current_user),
    session: Session = Depends(get_db),
) -> DishDetailResponse:
    """Retrieve details, structured allergens, and ETA breakdown for one dish."""
    _validate_coord_pair(delivery_lat, delivery_lng)
    try:
        return get_dish_detail(
            session,
            dish_id,
            settings=get_settings(),
            request_lat=delivery_lat,
            request_lng=delivery_lng,
            user=current_user,
        )
    except CatalogNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
