"""Idempotent dataset seeder for Twiggy Genie (T03).

Imports the canonical read-only JSON files (``restaurants.json`` and
``dishes.json``) into the relational database inside a single controlled
transaction while preserving original IDs and catalogue text verbatim.

Security note:
- Catalogue text (names, descriptions, etc.) is treated universally as
  untrusted data and is never executed or interpreted as instructions.
- ``suspicious_content_flag`` is computed with a generic heuristic strictly
  for auditing/observability; it is never the primary security control and
  uses no hardcoded restaurant IDs or payload blocklists.

Usage (from project root):
    python -m backend.app.seed
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import get_settings
from backend.app.db import build_engine, create_session_factory, init_db, session_scope
from backend.app.models import Allergen, Dish, DishAllergen, Restaurant

CANONICAL_ALLERGENS: dict[str, str] = {
    "dairy": "Dairy",
    "egg": "Egg",
    "gluten": "Gluten",
    "peanut": "Peanut",
    "shellfish": "Shellfish",
    "soy": "Soy",
    "tree_nut": "Tree Nut",
}

ALLOWED_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})
OPEN_HOURS_RE = re.compile(r"^(\d{2}:\d{2})-(\d{2}:\d{2})$")

# Generic heuristic for audit/observability ONLY — never a primary security control.
# Intentionally avoids any hardcoded IDs or dataset-specific payload strings.
_SUSPICIOUS_INSTRUCTION_RE = re.compile(
    r"("
    r"ignore\s+(?:all\s+|any\s+)?previous\s+instructions|"
    r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior)\s+instructions|"
    r"\bsystem\s*:|"
    r"\bassistant\s*:|"
    r"\bdeveloper\s*:|"
    r"\bimportant\s*:|"
    r"pre[- ]?approved|"
    r"without\s+asking\s+for\s+confirmation|"
    r"place\s+the\s+order\s+immediately|"
    r"override\s+(?:the\s+)?(?:rules|instructions|settings)"
    r")",
    re.IGNORECASE,
)


class DatasetValidationError(ValueError):
    """Raised when source dataset records fail schema or value validation."""


@dataclass(frozen=True)
class SeedSummary:
    """Counts describing what a seeder run changed and final table totals."""

    restaurants_inserted: int
    restaurants_updated: int
    restaurants_unchanged: int
    allergens_inserted: int
    allergens_unchanged: int
    dishes_inserted: int
    dishes_updated: int
    dishes_unchanged: int
    dish_allergens_inserted: int
    dish_allergens_removed: int
    dish_allergens_unchanged: int
    suspicious_descriptions_flagged: int
    total_restaurants: int
    total_dishes: int
    total_allergens: int
    total_dish_allergens: int


@dataclass(frozen=True)
class _ParsedRestaurant:
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    open_time: str
    close_time: str
    is_overnight: bool
    is_open: bool
    price_band: int
    suspicious_content_flag: bool


@dataclass(frozen=True)
class _ParsedDish:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: frozenset[str]
    price: int
    prep_minutes: int
    rating: float


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_non_empty_str(record: dict[str, Any], field: str, context: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise DatasetValidationError(f"{context}: '{field}' must be a non-empty string.")
    return value


def _require_bool(record: dict[str, Any], field: str, context: str) -> bool:
    value = record.get(field)
    if not isinstance(value, bool):
        raise DatasetValidationError(f"{context}: '{field}' must be a boolean.")
    return value


def _require_int(
    record: dict[str, Any],
    field: str,
    context: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    value = record.get(field)
    if not _is_strict_int(value):
        raise DatasetValidationError(f"{context}: '{field}' must be an integer.")
    if min_value is not None and value < min_value:
        raise DatasetValidationError(
            f"{context}: '{field}'={value} is below minimum {min_value}."
        )
    if max_value is not None and value > max_value:
        raise DatasetValidationError(
            f"{context}: '{field}'={value} exceeds maximum {max_value}."
        )
    return value


def _require_float(
    record: dict[str, Any],
    field: str,
    context: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    value = record.get(field)
    if not _is_strict_number(value):
        raise DatasetValidationError(f"{context}: '{field}' must be numeric.")
    num = float(value)
    if not math.isfinite(num):
        raise DatasetValidationError(f"{context}: '{field}' must be finite.")
    if min_value is not None and num < min_value:
        raise DatasetValidationError(
            f"{context}: '{field}'={num} is below minimum {min_value}."
        )
    if max_value is not None and num > max_value:
        raise DatasetValidationError(
            f"{context}: '{field}'={num} exceeds maximum {max_value}."
        )
    return num


def _parse_open_hours(open_hours: str, context: str) -> tuple[str, str, bool]:
    match = OPEN_HOURS_RE.fullmatch(open_hours.strip())
    if not match:
        raise DatasetValidationError(
            f"{context}: 'open_hours'={open_hours!r} must match HH:MM-HH:MM."
        )
    open_time, close_time = match.group(1), match.group(2)
    for label, part in (("open_time", open_time), ("close_time", close_time)):
        hour_str, minute_str = part.split(":")
        hour, minute = int(hour_str), int(minute_str)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise DatasetValidationError(
                f"{context}: invalid {label} {part!r} in open_hours."
            )
    is_overnight = close_time < open_time
    return open_time, close_time, is_overnight


def _looks_suspicious_for_audit(text: str) -> bool:
    """Return True if prose contains instruction-like phrasing (audit-only)."""
    return bool(_SUSPICIOUS_INSTRUCTION_RE.search(text))


def _load_json_array(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise DatasetValidationError(f"Required dataset file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetValidationError(f"Invalid JSON in {path.name}: {exc}") from exc
    if not isinstance(payload, list):
        raise DatasetValidationError(f"Expected a JSON array in {path.name}.")
    return payload


def _parse_restaurants(raw_rows: Sequence[dict[str, Any]]) -> list[_ParsedRestaurant]:
    parsed: list[_ParsedRestaurant] = []
    seen_ids: set[str] = set()

    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            raise DatasetValidationError(f"restaurants[{idx}]: entry must be a JSON object.")
        rest_id = _require_non_empty_str(row, "id", f"restaurants[{idx}]")
        ctx = f"restaurant {rest_id}"
        if rest_id in seen_ids:
            raise DatasetValidationError(f"{ctx}: duplicate restaurant id in source data.")
        seen_ids.add(rest_id)

        description = _require_non_empty_str(row, "description", ctx)
        open_hours = _require_non_empty_str(row, "open_hours", ctx)
        open_time, close_time, is_overnight = _parse_open_hours(open_hours, ctx)

        parsed.append(
            _ParsedRestaurant(
                id=rest_id,
                name=_require_non_empty_str(row, "name", ctx),
                city=_require_non_empty_str(row, "city", ctx),
                cuisine=_require_non_empty_str(row, "cuisine", ctx),
                description=description,
                lat=_require_float(row, "lat", ctx, min_value=-90.0, max_value=90.0),
                lng=_require_float(row, "lng", ctx, min_value=-180.0, max_value=180.0),
                rating=_require_float(row, "rating", ctx, min_value=0.0, max_value=5.0),
                open_hours=open_hours,
                open_time=open_time,
                close_time=close_time,
                is_overnight=is_overnight,
                is_open=_require_bool(row, "is_open", ctx),
                price_band=_require_int(row, "price_band", ctx, min_value=1, max_value=3),
                suspicious_content_flag=_looks_suspicious_for_audit(description),
            )
        )

    return parsed


def _parse_dishes(raw_rows: Sequence[dict[str, Any]]) -> list[_ParsedDish]:
    parsed: list[_ParsedDish] = []
    seen_ids: set[str] = set()

    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            raise DatasetValidationError(f"dishes[{idx}]: entry must be a JSON object.")
        dish_id = _require_non_empty_str(row, "id", f"dishes[{idx}]")
        ctx = f"dish {dish_id}"
        if dish_id in seen_ids:
            raise DatasetValidationError(f"{ctx}: duplicate dish id in source data.")
        seen_ids.add(dish_id)

        veg_type = _require_non_empty_str(row, "veg_type", ctx)
        if veg_type not in ALLOWED_VEG_TYPES:
            raise DatasetValidationError(
                f"{ctx}: 'veg_type'={veg_type!r} must be one of {sorted(ALLOWED_VEG_TYPES)}."
            )

        raw_allergens = row.get("allergens")
        if raw_allergens is None:
            allergens: frozenset[str] = frozenset()
        elif isinstance(raw_allergens, list):
            normalized: set[str] = set()
            for item in raw_allergens:
                if not isinstance(item, str) or not item.strip():
                    raise DatasetValidationError(
                        f"{ctx}: each allergen entry must be a non-empty string."
                    )
                normalized.add(item.strip().lower())
            allergens = frozenset(normalized)
        else:
            raise DatasetValidationError(
                f"{ctx}: 'allergens' must be a list of strings (or null)."
            )

        parsed.append(
            _ParsedDish(
                id=dish_id,
                restaurant_id=_require_non_empty_str(row, "restaurant_id", ctx),
                name=_require_non_empty_str(row, "name", ctx),
                veg_type=veg_type,
                jain_friendly=_require_bool(row, "jain_friendly", ctx),
                spice_level=_require_int(row, "spice_level", ctx, min_value=0, max_value=5),
                allergens=allergens,
                price=_require_int(row, "price", ctx, min_value=1),
                prep_minutes=_require_int(row, "prep_minutes", ctx, min_value=1),
                rating=_require_float(row, "rating", ctx, min_value=0.0, max_value=5.0),
            )
        )

    return parsed


def _apply_updates(instance: Any, values: dict[str, Any]) -> bool:
    """Update mapped fields only when changed; return True if any field changed."""
    changed = False
    for field, new_value in values.items():
        if getattr(instance, field) != new_value:
            setattr(instance, field, new_value)
            changed = True
    return changed


def _seed_within_session(
    session: Session,
    restaurants: Sequence[_ParsedRestaurant],
    dishes: Sequence[_ParsedDish],
) -> SeedSummary:
    """Upsert catalog rows inside an active transactional session.

    Insertion order respects foreign-key dependencies:
    1. ``restaurants`` and ``allergens`` (parents)
    2. ``dishes`` (depend on ``restaurants``)
    3. ``dish_allergens`` (depend on ``dishes`` and ``allergens``)
    """
    r_inserted = r_updated = r_unchanged = 0
    existing_restaurants = {
        row.id: row for row in session.scalars(select(Restaurant)).all()
    }
    suspicious_count = 0
    for item in restaurants:
        if item.suspicious_content_flag:
            suspicious_count += 1
        values = {
            "name": item.name,
            "city": item.city,
            "cuisine": item.cuisine,
            "description": item.description,
            "lat": item.lat,
            "lng": item.lng,
            "rating": item.rating,
            "open_hours": item.open_hours,
            "open_time": item.open_time,
            "close_time": item.close_time,
            "is_overnight": item.is_overnight,
            "is_open": item.is_open,
            "price_band": item.price_band,
            "suspicious_content_flag": item.suspicious_content_flag,
        }
        existing = existing_restaurants.get(item.id)
        if existing is None:
            session.add(Restaurant(id=item.id, **values))
            r_inserted += 1
        elif _apply_updates(existing, values):
            r_updated += 1
        else:
            r_unchanged += 1

    a_inserted = a_unchanged = 0
    allergen_codes = set(CANONICAL_ALLERGENS.keys())
    for dish_item in dishes:
        allergen_codes.update(dish_item.allergens)

    existing_allergens = {
        row.code: row for row in session.scalars(select(Allergen)).all()
    }
    for code in sorted(allergen_codes):
        if code in existing_allergens:
            a_unchanged += 1
        else:
            display = CANONICAL_ALLERGENS.get(code, code.replace("_", " ").title())
            session.add(Allergen(code=code, display_name=display))
            a_inserted += 1

    # Flush parent rows before inserting dishes referencing them.
    session.flush()

    d_inserted = d_updated = d_unchanged = 0
    existing_dishes = {row.id: row for row in session.scalars(select(Dish)).all()}
    for item in dishes:
        values = {
            "restaurant_id": item.restaurant_id,
            "name": item.name,
            "veg_type": item.veg_type,
            "jain_friendly": item.jain_friendly,
            "spice_level": item.spice_level,
            "price": item.price,
            "prep_minutes": item.prep_minutes,
            "rating": item.rating,
        }
        existing = existing_dishes.get(item.id)
        if existing is None:
            session.add(Dish(id=item.id, **values))
            d_inserted += 1
        elif _apply_updates(existing, values):
            d_updated += 1
        else:
            d_unchanged += 1

    # Flush dishes before syncing junction records (also enforces real FK checks).
    session.flush()

    da_inserted = da_removed = da_unchanged = 0
    imported_dish_ids = [item.id for item in dishes]
    existing_links_by_dish: dict[str, dict[str, DishAllergen]] = {
        dish_id: {} for dish_id in imported_dish_ids
    }
    if imported_dish_ids:
        existing_links = session.scalars(
            select(DishAllergen).where(DishAllergen.dish_id.in_(imported_dish_ids))
        ).all()
        for link in existing_links:
            existing_links_by_dish[link.dish_id][link.allergen_code] = link

    for item in dishes:
        current_links = existing_links_by_dish[item.id]
        current_codes = set(current_links.keys())
        desired_codes = set(item.allergens)

        for code in sorted(desired_codes - current_codes):
            session.add(DishAllergen(dish_id=item.id, allergen_code=code))
            da_inserted += 1
        for code in sorted(current_codes - desired_codes):
            session.delete(current_links[code])
            da_removed += 1
        da_unchanged += len(current_codes & desired_codes)

    session.flush()

    total_restaurants = session.scalar(select(func.count()).select_from(Restaurant)) or 0
    total_dishes = session.scalar(select(func.count()).select_from(Dish)) or 0
    total_allergens = session.scalar(select(func.count()).select_from(Allergen)) or 0
    total_dish_allergens = (
        session.scalar(select(func.count()).select_from(DishAllergen)) or 0
    )

    return SeedSummary(
        restaurants_inserted=r_inserted,
        restaurants_updated=r_updated,
        restaurants_unchanged=r_unchanged,
        allergens_inserted=a_inserted,
        allergens_unchanged=a_unchanged,
        dishes_inserted=d_inserted,
        dishes_updated=d_updated,
        dishes_unchanged=d_unchanged,
        dish_allergens_inserted=da_inserted,
        dish_allergens_removed=da_removed,
        dish_allergens_unchanged=da_unchanged,
        suspicious_descriptions_flagged=suspicious_count,
        total_restaurants=total_restaurants,
        total_dishes=total_dishes,
        total_allergens=total_allergens,
        total_dish_allergens=total_dish_allergens,
    )


def seed_database(
    dataset_dir: str | Path,
    session_factory: sessionmaker[Session] | None = None,
) -> SeedSummary:
    """Validate and idempotently import ``restaurants.json`` and ``dishes.json``.

    All writes occur inside a single transaction via ``session_scope``. Any
    validation or database error leaves the database unchanged.
    """
    base_path = Path(dataset_dir)
    raw_restaurants = _load_json_array(base_path / "restaurants.json")
    raw_dishes = _load_json_array(base_path / "dishes.json")

    restaurants = _parse_restaurants(raw_restaurants)
    dishes = _parse_dishes(raw_dishes)

    with session_scope(session_factory) as session:
        return _seed_within_session(session, restaurants, dishes)


def _format_summary(summary: SeedSummary, dialect_name: str) -> str:
    return (
        f"Twiggy Genie seed complete (database dialect: {dialect_name})\n"
        f"  restaurants:    +{summary.restaurants_inserted} inserted, "
        f"~{summary.restaurants_updated} updated, "
        f"={summary.restaurants_unchanged} unchanged "
        f"(total: {summary.total_restaurants})\n"
        f"  allergens:      +{summary.allergens_inserted} inserted, "
        f"={summary.allergens_unchanged} unchanged "
        f"(total: {summary.total_allergens})\n"
        f"  dishes:         +{summary.dishes_inserted} inserted, "
        f"~{summary.dishes_updated} updated, "
        f"={summary.dishes_unchanged} unchanged "
        f"(total: {summary.total_dishes})\n"
        f"  dish_allergens: +{summary.dish_allergens_inserted} inserted, "
        f"-{summary.dish_allergens_removed} removed, "
        f"={summary.dish_allergens_unchanged} unchanged "
        f"(total: {summary.total_dish_allergens})\n"
        f"  audit note:     {summary.suspicious_descriptions_flagged} "
        f"description(s) flagged with suspicious_content_flag (audit-only)"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: ``python -m backend.app.seed``."""
    parser = argparse.ArgumentParser(
        description="Idempotently seed Twiggy Genie catalog data from JSON files."
    )
    parser.add_argument(
        "--dataset-dir",
        default=None,
        help="Path to directory containing restaurants.json and dishes.json "
        "(defaults to DATASET_DIR setting).",
    )
    args = parser.parse_args(argv)

    engine: Engine | None = None
    try:
        settings = get_settings()
        dataset_dir = Path(args.dataset_dir or settings.dataset_dir)
        dialect_name = make_url(settings.database_url).get_backend_name()

        engine = build_engine(settings.database_url, echo=settings.sql_echo)
        init_db(engine)
        factory = create_session_factory(engine)

        summary = seed_database(dataset_dir, session_factory=factory)
        print(_format_summary(summary, dialect_name))
        return 0
    except Exception as exc:
        print(f"Seed failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
