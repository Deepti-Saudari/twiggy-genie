"""Reusable deterministic delivery ETA and Haversine distance service (T05).

Assumptions (all configurable via ``Settings`` / environment variables):
- Earth radius for Haversine great-circle distance: ``6371.0`` km.
- Urban average travel speed: ``AVG_SPEED_KMH`` (default ``25.0`` km/h).
- Pickup/handoff buffer added to travel time: ``HANDOFF_BUFFER_MINUTES`` (default ``5`` min).
- Multi-item kitchen prep aggregation (for future cart use): ``PREP_AGGREGATION`` (``max`` | ``sum``).
- When delivery coordinates are missing, we fall back to standard city-center
  coordinates ONLY if the city is known and label ``coords_source="city_center_fallback"``.
  If no coordinates can be resolved at all, travel time and total ETA return ``None``
  (never inventing fake travel times).
- Distance is rounded to 1 decimal place for display to avoid misleading precision.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_RADIUS_KM = 6371.0

# Standard approximate city-center fallback coordinates for the 6 dataset cities.
# Keys are lowercase for case-insensitive lookup.
CITY_DEFAULT_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "chennai": (13.0827, 80.2707),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "mumbai": (19.0760, 72.8777),
    "pune": (18.5204, 73.8567),
}


@dataclass(frozen=True)
class DeliveryCoords:
    """Resolved delivery coordinates with explicit provenance."""

    lat: float | None
    lng: float | None
    source: str  # "request" | "profile" | "city_center_fallback" | "unavailable"


@dataclass(frozen=True)
class ETABreakdown:
    """Structured ETA separating preparation time, travel time, and total ETA."""

    prep_minutes: int | None
    travel_minutes: int | None
    total_eta_minutes: int | None
    distance_km: float | None
    coords_source: str
    note: str | None = None


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS-84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    # Clamp floating-point noise cleanly inside [0, 1].
    a = min(1.0, max(0.0, a))
    central_angle = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_KM * central_angle


def resolve_delivery_coords(
    *,
    request_lat: float | None = None,
    request_lng: float | None = None,
    profile_lat: float | None = None,
    profile_lng: float | None = None,
    fallback_city: str | None = None,
) -> DeliveryCoords:
    """Resolve user delivery coordinates using explicit precedence rules.

    Precedence:
    1. Request query coordinates (only when both lat and lng are supplied).
    2. Authenticated user profile coordinates (only when both are present).
    3. Known city-center fallback coordinates (explicitly labeled).
    4. Unavailable (``None, None`` — never invents coordinates).
    """
    if request_lat is not None and request_lng is not None:
        return DeliveryCoords(lat=request_lat, lng=request_lng, source="request")
    if profile_lat is not None and profile_lng is not None:
        return DeliveryCoords(lat=profile_lat, lng=profile_lng, source="profile")
    if fallback_city:
        city_coords = CITY_DEFAULT_COORDS.get(fallback_city.strip().lower())
        if city_coords is not None:
            return DeliveryCoords(
                lat=city_coords[0],
                lng=city_coords[1],
                source="city_center_fallback",
            )
    return DeliveryCoords(lat=None, lng=None, source="unavailable")


def aggregate_prep_minutes(prep_list: list[int], *, mode: str = "max") -> int | None:
    """Aggregate kitchen preparation times for a set of dishes."""
    if not prep_list:
        return None
    if mode == "sum":
        return sum(prep_list)
    return max(prep_list)


def calculate_eta(
    *,
    restaurant_lat: float,
    restaurant_lng: float,
    prep_minutes: int | None,
    delivery_coords: DeliveryCoords,
    avg_speed_kmh: float,
    handoff_buffer_minutes: int,
) -> ETABreakdown:
    """Calculate deterministic ETA separating prep time and travel time."""
    if delivery_coords.lat is None or delivery_coords.lng is None:
        return ETABreakdown(
            prep_minutes=prep_minutes,
            travel_minutes=None,
            total_eta_minutes=None,
            distance_km=None,
            coords_source="unavailable",
            note="Delivery coordinates unavailable; travel time cannot be estimated.",
        )

    raw_distance_km = haversine_km(
        restaurant_lat,
        restaurant_lng,
        delivery_coords.lat,
        delivery_coords.lng,
    )
    travel_minutes = math.ceil((raw_distance_km / avg_speed_kmh) * 60.0) + handoff_buffer_minutes
    total_eta = (prep_minutes + travel_minutes) if prep_minutes is not None else None
    note = (
        "Estimated using city-center fallback coordinates."
        if delivery_coords.source == "city_center_fallback"
        else None
    )

    return ETABreakdown(
        prep_minutes=prep_minutes,
        travel_minutes=travel_minutes,
        total_eta_minutes=total_eta,
        distance_km=round(raw_distance_km, 1),
        coords_source=delivery_coords.source,
        note=note,
    )
