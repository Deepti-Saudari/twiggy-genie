"""SQLAlchemy-backed restaurant, menu, and dish catalog query service (T05).

Design notes:
- Uses parameterized SQLAlchemy 2.x queries; never loads all 3,000 dishes into memory.
- Escapes SQL LIKE wildcards (``%``, ``_``, ``\\``) on keyword searches.
- Preserves restaurant descriptions verbatim and never treats catalogue text as instructions.
- Preserves original restaurant/dish IDs and repeated dish names within a restaurant.
- When a user is authenticated, profile diet and allergen rules act as a strict baseline
  that query parameters may narrow further, never relax.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.app.catalog_schemas import (
    DishBriefResponse,
    AvailabilityStatus,
    DishDetailResponse,
    DishResponse,
    ETADetail,
    LocationInfo,
    RestaurantDetailResponse,
    RestaurantMenuResponse,
    RestaurantSearchResponse,
    RestaurantSummaryResponse,
)
from backend.app.config import Settings
from backend.app.models import Dish, DishAllergen, Restaurant, User
from backend.app.services.auth import validate_allergen_codes
from backend.app.services.eta import (
    calculate_eta,
    resolve_delivery_coords,
)
from backend.app.services.hours import evaluate_restaurant_status

# Higher rank = stricter dietary restriction.
_DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "egg": 1,
    "veg": 2,
    "jain": 3,
}


class CatalogNotFoundError(Exception):
    """Raised when a requested restaurant or dish ID does not exist."""


@dataclass(frozen=True)
class RestaurantSearchParams:
    """Validated query parameters for restaurant discovery."""

    q: str | None = None
    city: str | None = None
    cuisine: str | None = None
    veg_only: bool = False
    diet: str | None = None
    exclude_allergens: tuple[str, ...] = ()
    price_band: int | None = None
    max_price_band: int | None = None
    min_rating: float | None = None
    is_open: bool | None = None
    min_eta_minutes: int | None = None
    max_eta_minutes: int | None = None
    delivery_lat: float | None = None
    delivery_lng: float | None = None
    limit: int = 20
    offset: int = 0
    # Dish-level criteria: a restaurant matches only if at least one dish satisfies
    # ALL of them (plus the caller's saved diet/allergen baseline).
    dish_q: str | None = None
    max_dish_price: int | None = None
    spice_min: int | None = None
    spice_max: int | None = None
    jain_only: bool = False

    @property
    def has_explicit_dish_filters(self) -> bool:
        return bool(
            self.dish_q
            or self.max_dish_price is not None
            or self.spice_min is not None
            or self.spice_max is not None
            or self.jain_only
        )


@dataclass(frozen=True)
class MenuSearchParams:
    """Validated query parameters for filtering a restaurant's menu."""

    q: str | None = None
    veg_type: str | None = None
    diet: str | None = None
    jain_only: bool = False
    exclude_allergens: tuple[str, ...] = ()
    spice_min: int | None = None
    spice_max: int | None = None
    min_price: int | None = None
    max_price: int | None = None
    safe_only: bool = False
    delivery_lat: float | None = None
    delivery_lng: float | None = None
    limit: int = 25
    offset: int = 0


def _escape_like(term: str) -> str:
    """Escape SQL LIKE wildcard characters so user keywords match literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains_ci(column: Any, term: str):
    pattern = f"%{_escape_like(term.strip().lower())}%"
    return func.lower(column).like(pattern, escape="\\")


def _effective_diet(requested_diet: str | None, user: User | None) -> str | None:
    """Merge requested diet with authenticated profile diet (stricter wins)."""
    profile_diet = user.diet if user is not None else None
    if requested_diet and profile_diet:
        if _DIET_STRICTNESS[profile_diet] >= _DIET_STRICTNESS[requested_diet]:
            return profile_diet
        return requested_diet
    return requested_diet or profile_diet


def _user_allergens(user: User | None) -> set[str]:
    if user is None:
        return set()
    return {link.allergen_code for link in user.allergen_links}


def _dish_diet_clauses(diet: str | None) -> list[Any]:
    if diet == "jain":
        return [Dish.veg_type == "veg", Dish.jain_friendly.is_(True)]
    if diet == "veg":
        return [Dish.veg_type == "veg"]
    if diet == "egg":
        return [Dish.veg_type.in_(("veg", "egg"))]
    return []


def _exclude_allergens_clause(allergen_codes: set[str]):
    return ~exists(
        select(1).where(
            DishAllergen.dish_id == Dish.id,
            DishAllergen.allergen_code.in_(sorted(allergen_codes)),
        )
    )


def _evaluate_dish_safety(
    dish: Dish,
    dish_allergens: list[str],
    user: User | None,
) -> tuple[bool | None, list[str]]:
    """Compute safety status of one dish against an authenticated user's profile."""
    if user is None:
        return None, []

    blocks: list[str] = []
    if user.diet == "jain":
        if dish.veg_type != "veg":
            blocks.append("DIET_VIOLATION:not_veg")
        if not dish.jain_friendly:
            blocks.append("JAIN_VIOLATION")
    elif user.diet == "veg" and dish.veg_type != "veg":
        blocks.append("DIET_VIOLATION:not_veg")
    elif user.diet == "egg" and dish.veg_type not in ("veg", "egg"):
        blocks.append("DIET_VIOLATION:nonveg")

    overlap = sorted(set(dish_allergens) & _user_allergens(user))
    for code in overlap:
        blocks.append(f"ALLERGEN_CONFLICT:{code}")

    return len(blocks) == 0, blocks


def _build_availability(
    restaurant: Restaurant,
    settings: Settings,
    now: datetime | None,
) -> AvailabilityStatus:
    status = evaluate_restaurant_status(
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        tz_name=settings.clock_tz,
        enforce_open_hours=settings.enforce_open_hours,
        now=now,
    )
    return AvailabilityStatus(
        is_open=status.is_open,
        open_hours=status.open_hours,
        within_open_hours=status.within_open_hours,
        is_orderable_now=status.is_orderable_now,
        status_reason=status.status_reason,
        timezone=status.timezone,
        checked_at_local=status.checked_at_local,
    )


def _build_eta(
    restaurant: Restaurant,
    prep_minutes: int | None,
    *,
    request_lat: float | None,
    request_lng: float | None,
    user: User | None,
    settings: Settings,
) -> ETADetail:
    coords = resolve_delivery_coords(
        request_lat=request_lat,
        request_lng=request_lng,
        profile_lat=user.delivery_lat if user is not None else None,
        profile_lng=user.delivery_lng if user is not None else None,
        fallback_city=restaurant.city,
    )
    eta = calculate_eta(
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        prep_minutes=prep_minutes,
        delivery_coords=coords,
        avg_speed_kmh=settings.avg_speed_kmh,
        handoff_buffer_minutes=settings.handoff_buffer_minutes,
    )
    return ETADetail(
        prep_minutes=eta.prep_minutes,
        travel_minutes=eta.travel_minutes,
        total_eta_minutes=eta.total_eta_minutes,
        distance_km=eta.distance_km,
        coords_source=eta.coords_source,
        note=eta.note,
    )


def _to_restaurant_summary(
    restaurant: Restaurant,
    *,
    min_prep_minutes: int | None,
    has_veg_options: bool,
    matching_dish_count: int | None,
    request_lat: float | None,
    request_lng: float | None,
    user: User | None,
    settings: Settings,
    now: datetime | None,
) -> RestaurantSummaryResponse:
    return RestaurantSummaryResponse(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        description=restaurant.description,
        rating=restaurant.rating,
        price_band=restaurant.price_band,
        location=LocationInfo(
            city=restaurant.city,
            lat=restaurant.lat,
            lng=restaurant.lng,
        ),
        availability=_build_availability(restaurant, settings, now),
        delivery_eta=_build_eta(
            restaurant,
            min_prep_minutes,
            request_lat=request_lat,
            request_lng=request_lng,
            user=user,
            settings=settings,
        ),
        has_veg_options=has_veg_options,
        matching_dish_count=matching_dish_count,
    )


def _apply_restaurant_filters(
    stmt: Select[Any],
    params: RestaurantSearchParams,
    effective_diet: str | None,
    effective_allergens: set[str],
    has_dish_criteria: bool,
) -> Select[Any]:
    if params.q:
        stmt = stmt.where(
            or_(
                _contains_ci(Restaurant.name, params.q),
                _contains_ci(Restaurant.cuisine, params.q),
                _contains_ci(Restaurant.description, params.q),
            )
        )
    if params.city:
        stmt = stmt.where(func.lower(Restaurant.city) == params.city.strip().lower())
    if params.cuisine:
        stmt = stmt.where(
            func.lower(Restaurant.cuisine) == params.cuisine.strip().lower()
        )
    if params.price_band is not None:
        stmt = stmt.where(Restaurant.price_band == params.price_band)
    if params.max_price_band is not None:
        stmt = stmt.where(Restaurant.price_band <= params.max_price_band)
    if params.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= params.min_rating)
    if params.is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(params.is_open))

    if has_dish_criteria:
        dish_predicates = [Dish.restaurant_id == Restaurant.id]
        dish_predicates.extend(_search_dish_predicates(params, effective_diet, effective_allergens))
        stmt = stmt.where(exists(select(1).where(*dish_predicates)))

    return stmt


def _search_dish_predicates(
    params: RestaurantSearchParams,
    effective_diet: str | None,
    effective_allergens: set[str],
) -> list[Any]:
    """Dish-level predicates shared by restaurant filtering, counts and previews."""
    predicates: list[Any] = list(_dish_diet_clauses(effective_diet))
    if params.veg_only:
        predicates.append(Dish.veg_type == "veg")
    if params.jain_only:
        predicates.extend([Dish.veg_type == "veg", Dish.jain_friendly.is_(True)])
    if effective_allergens:
        predicates.append(_exclude_allergens_clause(effective_allergens))
    if params.dish_q:
        # Every keyword must appear (order-insensitive): "chicken biryani" matches
        # "Hyderabadi Chicken Biryani".
        for token in params.dish_q.split()[:6]:
            predicates.append(_contains_ci(Dish.name, token))
    if params.max_dish_price is not None:
        predicates.append(Dish.price <= params.max_dish_price)
    if params.spice_min is not None:
        predicates.append(Dish.spice_level >= params.spice_min)
    if params.spice_max is not None:
        predicates.append(Dish.spice_level <= params.spice_max)
    return predicates


def _matching_dish_count_subquery(
    params: RestaurantSearchParams,
    effective_diet: str | None,
    effective_allergens: set[str],
):
    dish_predicates = [Dish.restaurant_id == Restaurant.id]
    dish_predicates.extend(_search_dish_predicates(params, effective_diet, effective_allergens))
    return (
        select(func.count(Dish.id))
        .where(*dish_predicates)
        .correlate(Restaurant)
        .scalar_subquery()
    )


MAX_TOP_MATCHING_DISHES = 3


def search_restaurants(
    session: Session,
    params: RestaurantSearchParams,
    *,
    settings: Settings,
    user: User | None = None,
    now: datetime | None = None,
) -> RestaurantSearchResponse:
    """Search restaurants; with dish-level filters, attach the best matching dishes.

    The previews let an agent go from one search straight to an exact dish_id
    without paging through every menu. Previews obey the same predicates
    (including the caller's diet/allergen baseline) as the restaurant filter.
    """
    response = _search_restaurants_core(
        session, params, settings=settings, user=user, now=now
    )
    if not params.has_explicit_dish_filters or not response.items:
        return response

    effective_allergens = set(
        validate_allergen_codes(session, list(params.exclude_allergens))
    ) | _user_allergens(user)
    effective_diet = _effective_diet(params.diet, user)
    page_ids = [item.id for item in response.items]
    dish_stmt = (
        select(Dish)
        .options(selectinload(Dish.allergen_links))
        .where(
            Dish.restaurant_id.in_(page_ids),
            *_search_dish_predicates(params, effective_diet, effective_allergens),
        )
        .order_by(Dish.restaurant_id, Dish.rating.desc(), Dish.price.asc(), Dish.id.asc())
    )
    by_restaurant: dict[str, list[DishBriefResponse]] = {}
    for dish in session.scalars(dish_stmt).all():
        bucket = by_restaurant.setdefault(dish.restaurant_id, [])
        if len(bucket) >= MAX_TOP_MATCHING_DISHES:
            continue
        bucket.append(
            DishBriefResponse(
                id=dish.id,
                name=dish.name,
                price=dish.price,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=sorted(link.allergen_code for link in dish.allergen_links),
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
            )
        )
    for item in response.items:
        item.top_matching_dishes = by_restaurant.get(item.id, [])
    return response


def _search_restaurants_core(
    session: Session,
    params: RestaurantSearchParams,
    *,
    settings: Settings,
    user: User | None = None,
    now: datetime | None = None,
) -> RestaurantSearchResponse:
    """Search and paginate restaurants using SQL-level filtering and ETA bounds."""
    validated_extra = validate_allergen_codes(session, list(params.exclude_allergens))
    effective_allergens = set(validated_extra) | _user_allergens(user)
    effective_diet = _effective_diet(params.diet, user)
    has_dish_criteria = bool(
        params.veg_only
        or effective_diet
        or effective_allergens
        or params.has_explicit_dish_filters
    )

    min_prep_sq = (
        select(func.min(Dish.prep_minutes))
        .where(Dish.restaurant_id == Restaurant.id)
        .correlate(Restaurant)
        .scalar_subquery()
        .label("min_prep_minutes")
    )
    has_veg_sq = exists(
        select(1).where(Dish.restaurant_id == Restaurant.id, Dish.veg_type == "veg")
    ).label("has_veg_options")
    match_count_sq = (
        _matching_dish_count_subquery(params, effective_diet, effective_allergens).label(
            "matching_dish_count"
        )
        if has_dish_criteria
        else None
    )

    eta_filter_active = (
        params.min_eta_minutes is not None or params.max_eta_minutes is not None
    )

    if not eta_filter_active:
        count_stmt = _apply_restaurant_filters(
            select(func.count(Restaurant.id)),
            params,
            effective_diet,
            effective_allergens,
            has_dish_criteria,
        )
        total = int(session.scalar(count_stmt) or 0)

        columns: list[Any] = [Restaurant, min_prep_sq, has_veg_sq]
        if match_count_sq is not None:
            columns.append(match_count_sq)
        data_stmt = _apply_restaurant_filters(
            select(*columns),
            params,
            effective_diet,
            effective_allergens,
            has_dish_criteria,
        )
        data_stmt = (
            data_stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())
            .offset(params.offset)
            .limit(params.limit)
        )
        rows = session.execute(data_stmt).all()
        items = [
            _to_restaurant_summary(
                row[0],
                min_prep_minutes=row[1],
                has_veg_options=bool(row[2]),
                matching_dish_count=int(row[3]) if match_count_sq is not None else None,
                request_lat=params.delivery_lat,
                request_lng=params.delivery_lng,
                user=user,
                settings=settings,
                now=now,
            )
            for row in rows
        ]
        return RestaurantSearchResponse(
            items=items,
            total=total,
            limit=params.limit,
            offset=params.offset,
            has_more=(params.offset + len(items)) < total,
        )

    # ETA-filtered path: fetch lightweight projections only (never loads dishes/descriptions).
    proj_stmt = _apply_restaurant_filters(
        select(
            Restaurant.id,
            Restaurant.lat,
            Restaurant.lng,
            Restaurant.city,
            Restaurant.rating,
            min_prep_sq,
        ),
        params,
        effective_diet,
        effective_allergens,
        has_dish_criteria,
    ).order_by(Restaurant.rating.desc(), Restaurant.id.asc())

    matching_ids: list[str] = []
    for rid, rlat, rlng, rcity, _rrating, min_prep in session.execute(proj_stmt).all():
        coords = resolve_delivery_coords(
            request_lat=params.delivery_lat,
            request_lng=params.delivery_lng,
            profile_lat=user.delivery_lat if user is not None else None,
            profile_lng=user.delivery_lng if user is not None else None,
            fallback_city=rcity,
        )
        eta = calculate_eta(
            restaurant_lat=rlat,
            restaurant_lng=rlng,
            prep_minutes=min_prep,
            delivery_coords=coords,
            avg_speed_kmh=settings.avg_speed_kmh,
            handoff_buffer_minutes=settings.handoff_buffer_minutes,
        )
        if eta.total_eta_minutes is None:
            continue
        if params.min_eta_minutes is not None and eta.total_eta_minutes < params.min_eta_minutes:
            continue
        if params.max_eta_minutes is not None and eta.total_eta_minutes > params.max_eta_minutes:
            continue
        matching_ids.append(rid)

    total = len(matching_ids)
    page_ids = matching_ids[params.offset : params.offset + params.limit]
    if not page_ids:
        return RestaurantSearchResponse(
            items=[],
            total=total,
            limit=params.limit,
            offset=params.offset,
            has_more=False,
        )

    columns = [Restaurant, min_prep_sq, has_veg_sq]
    if match_count_sq is not None:
        columns.append(match_count_sq)
    page_stmt = (
        select(*columns)
        .where(Restaurant.id.in_(page_ids))
        .order_by(Restaurant.rating.desc(), Restaurant.id.asc())
    )
    rows = session.execute(page_stmt).all()
    items = [
        _to_restaurant_summary(
            row[0],
            min_prep_minutes=row[1],
            has_veg_options=bool(row[2]),
            matching_dish_count=int(row[3]) if match_count_sq is not None else None,
            request_lat=params.delivery_lat,
            request_lng=params.delivery_lng,
            user=user,
            settings=settings,
            now=now,
        )
        for row in rows
    ]
    return RestaurantSearchResponse(
        items=items,
        total=total,
        limit=params.limit,
        offset=params.offset,
        has_more=(params.offset + len(items)) < total,
    )


def get_restaurant_detail(
    session: Session,
    restaurant_id: str,
    *,
    settings: Settings,
    request_lat: float | None = None,
    request_lng: float | None = None,
    user: User | None = None,
    now: datetime | None = None,
) -> RestaurantDetailResponse:
    """Return full public details for one restaurant or raise ``CatalogNotFoundError``."""
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CatalogNotFoundError(f"Restaurant {restaurant_id!r} not found.")

    stats = session.execute(
        select(
            func.count(Dish.id),
            func.min(Dish.price),
            func.max(Dish.price),
            func.min(Dish.prep_minutes),
        ).where(Dish.restaurant_id == restaurant_id)
    ).one()
    dish_count, min_price, max_price, min_prep = stats
    has_veg = bool(
        session.scalar(
            select(
                exists(
                    select(1).where(
                        Dish.restaurant_id == restaurant_id,
                        Dish.veg_type == "veg",
                    )
                )
            )
        )
    )

    return RestaurantDetailResponse(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        description=restaurant.description,
        rating=restaurant.rating,
        price_band=restaurant.price_band,
        location=LocationInfo(
            city=restaurant.city,
            lat=restaurant.lat,
            lng=restaurant.lng,
        ),
        availability=_build_availability(restaurant, settings, now),
        delivery_eta=_build_eta(
            restaurant,
            min_prep,
            request_lat=request_lat,
            request_lng=request_lng,
            user=user,
            settings=settings,
        ),
        dish_count=int(dish_count or 0),
        min_dish_price=min_price,
        max_dish_price=max_price,
        has_veg_options=has_veg,
    )


def get_restaurant_menu(
    session: Session,
    restaurant_id: str,
    params: MenuSearchParams,
    *,
    settings: Settings,
    user: User | None = None,
    now: datetime | None = None,
) -> RestaurantMenuResponse:
    """Return filtered, paginated menu dishes for one restaurant."""
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CatalogNotFoundError(f"Restaurant {restaurant_id!r} not found.")

    validated_extra = validate_allergen_codes(session, list(params.exclude_allergens))
    effective_allergens = set(validated_extra)
    if params.safe_only:
        effective_allergens |= _user_allergens(user)

    effective_diet = (
        _effective_diet(params.diet, user) if params.safe_only else params.diet
    )

    conditions: list[Any] = [Dish.restaurant_id == restaurant_id]
    if params.q:
        conditions.append(_contains_ci(Dish.name, params.q))
    if params.veg_type:
        conditions.append(Dish.veg_type == params.veg_type)
    conditions.extend(_dish_diet_clauses(effective_diet))
    if params.jain_only:
        conditions.append(Dish.veg_type == "veg")
        conditions.append(Dish.jain_friendly.is_(True))
    if effective_allergens:
        conditions.append(_exclude_allergens_clause(effective_allergens))
    if params.spice_min is not None:
        conditions.append(Dish.spice_level >= params.spice_min)
    if params.spice_max is not None:
        conditions.append(Dish.spice_level <= params.spice_max)
    if params.min_price is not None:
        conditions.append(Dish.price >= params.min_price)
    if params.max_price is not None:
        conditions.append(Dish.price <= params.max_price)

    total = int(
        session.scalar(select(func.count(Dish.id)).where(*conditions)) or 0
    )

    dish_stmt = (
        select(Dish)
        .options(selectinload(Dish.allergen_links))
        .where(*conditions)
        .order_by(Dish.id.asc())
        .offset(params.offset)
        .limit(params.limit)
    )
    dishes = session.scalars(dish_stmt).all()

    items: list[DishResponse] = []
    for dish in dishes:
        allergen_codes = sorted(link.allergen_code for link in dish.allergen_links)
        is_safe, blocks = _evaluate_dish_safety(dish, allergen_codes, user)
        items.append(
            DishResponse(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=allergen_codes,
                price=dish.price,
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
                is_safe_for_user=is_safe,
                safety_blocks=blocks,
            )
        )

    min_prep = session.scalar(
        select(func.min(Dish.prep_minutes)).where(Dish.restaurant_id == restaurant_id)
    )
    has_veg = bool(
        session.scalar(
            select(
                exists(
                    select(1).where(
                        Dish.restaurant_id == restaurant_id,
                        Dish.veg_type == "veg",
                    )
                )
            )
        )
    )
    restaurant_summary = _to_restaurant_summary(
        restaurant,
        min_prep_minutes=min_prep,
        has_veg_options=has_veg,
        matching_dish_count=total,
        request_lat=params.delivery_lat,
        request_lng=params.delivery_lng,
        user=user,
        settings=settings,
        now=now,
    )

    return RestaurantMenuResponse(
        restaurant=restaurant_summary,
        items=items,
        total=total,
        limit=params.limit,
        offset=params.offset,
        has_more=(params.offset + len(items)) < total,
    )


def get_dish_detail(
    session: Session,
    dish_id: str,
    *,
    settings: Settings,
    request_lat: float | None = None,
    request_lng: float | None = None,
    user: User | None = None,
    now: datetime | None = None,
) -> DishDetailResponse:
    """Return detailed info for one dish including restaurant status and ETA."""
    dish = session.scalar(
        select(Dish)
        .options(selectinload(Dish.allergen_links), selectinload(Dish.restaurant))
        .where(Dish.id == dish_id)
    )
    if dish is None:
        raise CatalogNotFoundError(f"Dish {dish_id!r} not found.")

    allergen_codes = sorted(link.allergen_code for link in dish.allergen_links)
    is_safe, blocks = _evaluate_dish_safety(dish, allergen_codes, user)
    restaurant = dish.restaurant

    return DishDetailResponse(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        restaurant_name=restaurant.name,
        cuisine=restaurant.cuisine,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=allergen_codes,
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        is_safe_for_user=is_safe,
        safety_blocks=blocks,
        restaurant_availability=_build_availability(restaurant, settings, now),
        delivery_eta=_build_eta(
            restaurant,
            dish.prep_minutes,
            request_lat=request_lat,
            request_lng=request_lng,
            user=user,
            settings=settings,
        ),
    )
