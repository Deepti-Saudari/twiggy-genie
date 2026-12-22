"""Server-enforced dietary, allergen, and restaurant-availability guardrails (T06).

All safety rules here run exclusively in backend code — never relying on
frontend validation, client flags, or LLM prompts.

Jain compliance limitation:
- The supplied dataset exposes only a boolean ``jain_friendly`` flag without
  full ingredient lists or kitchen cross-contamination metadata.
- This module enforces ``veg_type == 'veg' AND jain_friendly is True`` and
  rejects everything else conservatively. Full ingredient-level Jain
  verification cannot be independently established from this dataset.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from backend.app.config import Settings
from backend.app.models import Dish, Restaurant, User
from backend.app.services.hours import RestaurantStatus, evaluate_restaurant_status

ALLOWED_DIETS = frozenset({"veg", "egg", "nonveg", "jain"})
ALLOWED_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})


class GuardrailViolation(Exception):
    """Structured rejection raised when a backend safety or business rule blocks an action."""

    def __init__(
        self,
        *,
        error_code: str,
        message: str,
        http_status: int = 403,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        self.details = details or {}
        super().__init__(message)

    def to_payload(self) -> dict[str, Any]:
        """Return a safe, structured error body without leaking internal data."""
        return {
            "error_code": self.error_code,
            "message": self.message,
            "details": self.details,
        }


def enforce_restaurant_orderable(
    restaurant: Restaurant,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> RestaurantStatus:
    """Reuse T05's availability service to block closed or out-of-hours restaurants."""
    status = evaluate_restaurant_status(
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        tz_name=settings.clock_tz,
        enforce_open_hours=settings.enforce_open_hours,
        now=now,
    )
    if status.is_orderable_now:
        return status

    if status.status_reason == "RESTAURANT_CLOSED":
        raise GuardrailViolation(
            error_code="RESTAURANT_CLOSED",
            message=f"Restaurant '{restaurant.name}' is currently closed and cannot accept items.",
            http_status=409,
            details={"restaurant_id": restaurant.id},
        )
    if status.status_reason == "OUTSIDE_OPEN_HOURS":
        raise GuardrailViolation(
            error_code="OUTSIDE_OPEN_HOURS",
            message=(
                f"Restaurant '{restaurant.name}' is outside its operating hours "
                f"({restaurant.open_hours} {status.timezone})."
            ),
            http_status=409,
            details={
                "restaurant_id": restaurant.id,
                "open_hours": restaurant.open_hours,
                "timezone": status.timezone,
            },
        )
    raise GuardrailViolation(
        error_code="INVALID_OPEN_HOURS",
        message=f"Restaurant '{restaurant.name}' availability could not be verified safely.",
        http_status=409,
        details={"restaurant_id": restaurant.id},
    )


def enforce_dish_allowed_for_user(
    *,
    user: User,
    dish: Dish,
    dish_allergens: Sequence[str] | None,
) -> None:
    """Enforce saved user dietary and allergen restrictions strictly server-side.

    Fails closed when structured dietary or allergen metadata is missing or invalid.
    """
    if dish_allergens is None:
        raise GuardrailViolation(
            error_code="ALLERGEN_DATA_MISSING",
            message="Structured allergen information is unavailable for this dish.",
            http_status=403,
            details={"dish_id": dish.id},
        )

    user_diet = user.diet
    if user_diet not in ALLOWED_DIETS:
        raise GuardrailViolation(
            error_code="DIET_DATA_INVALID",
            message="User dietary preference cannot be verified safely.",
            http_status=403,
        )

    dish_veg_type = dish.veg_type
    if dish_veg_type not in ALLOWED_VEG_TYPES:
        raise GuardrailViolation(
            error_code="DIET_DATA_INVALID",
            message="Dish dietary classification cannot be verified safely.",
            http_status=403,
            details={"dish_id": dish.id},
        )

    # 1. Dietary rules (fail closed).
    if user_diet == "jain":
        if dish_veg_type != "veg" or dish.jain_friendly is not True:
            raise GuardrailViolation(
                error_code="JAIN_VIOLATION",
                message=(
                    f"'{dish.name}' does not meet your Jain dietary restriction "
                    "(requires structured veg classification and jain_friendly=true)."
                ),
                http_status=403,
                details={
                    "dish_id": dish.id,
                    "veg_type": dish_veg_type,
                    "jain_friendly": dish.jain_friendly,
                },
            )
    elif user_diet == "veg":
        if dish_veg_type != "veg":
            raise GuardrailViolation(
                error_code="DIET_VIOLATION",
                message=(
                    f"'{dish.name}' is classified as '{dish_veg_type}', which violates "
                    "your vegetarian dietary preference."
                ),
                http_status=403,
                details={
                    "dish_id": dish.id,
                    "user_diet": "veg",
                    "dish_veg_type": dish_veg_type,
                },
            )
    elif user_diet == "egg":
        if dish_veg_type not in ("veg", "egg"):
            raise GuardrailViolation(
                error_code="DIET_VIOLATION",
                message=(
                    f"'{dish.name}' is classified as '{dish_veg_type}', which violates "
                    "your eggetarian dietary preference."
                ),
                http_status=403,
                details={
                    "dish_id": dish.id,
                    "user_diet": "eggetarian",
                    "dish_veg_type": dish_veg_type,
                },
            )
    # "nonveg" allows veg, egg, and nonveg dishes (still subject to allergen checks).

    # 2. Structured allergen exclusion (exact canonical code intersection).
    normalized_dish_allergens: set[str] = set()
    for code in dish_allergens:
        if not isinstance(code, str) or not code.strip():
            raise GuardrailViolation(
                error_code="ALLERGEN_DATA_INVALID",
                message="Dish allergen metadata is malformed and cannot be verified safely.",
                http_status=403,
                details={"dish_id": dish.id},
            )
        normalized_dish_allergens.add(code.strip().lower())

    user_allergens = {
        link.allergen_code.strip().lower() for link in user.allergen_links
    }
    conflicts = sorted(normalized_dish_allergens & user_allergens)
    if conflicts:
        raise GuardrailViolation(
            error_code="ALLERGEN_CONFLICT",
            message=(
                f"'{dish.name}' contains restricted allergen(s): "
                f"{', '.join(conflicts)}."
            ),
            http_status=403,
            details={
                "dish_id": dish.id,
                "conflicting_allergens": conflicts,
            },
        )
