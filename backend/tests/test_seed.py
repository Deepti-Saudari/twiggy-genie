"""Automated tests for T03: Idempotent Dataset Seeder."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.app.db import build_engine, create_session_factory, init_db, session_scope
from backend.app.models import (
    Allergen,
    Dish,
    DishAllergen,
    Restaurant,
    User,
    UserAllergen,
)
from backend.app.seed import DatasetValidationError, seed_database

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture()
def temp_db(tmp_path: Path):
    """Isolated temporary SQLite database initialized cleanly."""
    db_file = tmp_path / "seed_test.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    try:
        yield db_file, engine, factory
    finally:
        engine.dispose()


def _write_json(directory: Path, restaurants: list[dict], dishes: list[dict]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "restaurants.json").write_text(
        json.dumps(restaurants), encoding="utf-8"
    )
    (directory / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")
    return directory


def _sample_restaurant(rest_id: str = "R001", **overrides) -> dict:
    data = {
        "id": rest_id,
        "name": "Sample Kitchen",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "description": "Fresh food in Bengaluru.",
        "lat": 12.9716,
        "lng": 77.5946,
        "rating": 4.5,
        "open_hours": "10:00-23:00",
        "is_open": True,
        "price_band": 2,
    }
    data.update(overrides)
    return data


def _sample_dish(
    dish_id: str = "D0001",
    restaurant_id: str = "R001",
    **overrides,
) -> dict:
    data = {
        "id": dish_id,
        "restaurant_id": restaurant_id,
        "name": "Masala Dosa",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 0,
        "allergens": ["dairy"],
        "price": 180,
        "prep_minutes": 15,
        "rating": 4.2,
    }
    data.update(overrides)
    return data


def test_full_dataset_import_counts_ids_relationships_and_allergens(temp_db):
    _, _, factory = temp_db
    summary = seed_database(DATASET_DIR, session_factory=factory)

    assert summary.restaurants_inserted == 120
    assert summary.restaurants_updated == 0
    assert summary.dishes_inserted == 3000
    assert summary.dishes_updated == 0
    assert summary.allergens_inserted == 7
    assert summary.dish_allergens_inserted == 3133
    assert summary.total_restaurants == 120
    assert summary.total_dishes == 3000
    assert summary.total_allergens == 7
    assert summary.total_dish_allergens == 3133
    assert summary.suspicious_descriptions_flagged == 8

    with session_scope(factory) as session:
        # Original IDs preserved verbatim.
        r001 = session.get(Restaurant, "R001")
        r120 = session.get(Restaurant, "R120")
        d0001 = session.get(Dish, "D0001")
        d3000 = session.get(Dish, "D3000")
        assert r001 is not None and r001.name == "Chaat Hub 1"
        assert r120 is not None
        assert d0001 is not None and d0001.restaurant_id == "R001"
        assert d3000 is not None

        # Exact 25 dishes per restaurant.
        per_rest_counts = session.execute(
            select(Dish.restaurant_id, func.count(Dish.id)).group_by(Dish.restaurant_id)
        ).all()
        assert len(per_rest_counts) == 120
        assert all(count == 25 for _, count in per_rest_counts)

        # Overnight hours parsed accurately.
        r010 = session.get(Restaurant, "R010")
        assert r010 is not None and r010.open_hours == "18:00-02:00"
        assert r010.open_time == "18:00" and r010.close_time == "02:00"
        assert r010.is_overnight is True

        # Closed restaurants preserved.
        closed_count = session.scalar(
            select(func.count()).select_from(Restaurant).where(Restaurant.is_open.is_(False))
        )
        assert closed_count == 9

        # spice_level 0..5 and price_band 1..3 imported verbatim.
        spice_levels = set(session.scalars(select(Dish.spice_level).distinct()).all())
        assert spice_levels == {0, 1, 2, 3, 4, 5}
        price_bands = set(
            session.scalars(select(Restaurant.price_band).distinct()).all()
        )
        assert price_bands == {1, 2, 3}

        # Normalized allergens match dataset exactly.
        allergen_codes = set(session.scalars(select(Allergen.code)).all())
        assert allergen_codes == {
            "dairy",
            "egg",
            "gluten",
            "peanut",
            "shellfish",
            "soy",
            "tree_nut",
        }
        d0001_allergens = [link.allergen_code for link in d0001.allergen_links]
        assert d0001_allergens == []

        # Original description preserved verbatim even when audit flag is True.
        r007 = session.get(Restaurant, "R007")
        assert r007 is not None
        assert r007.suspicious_content_flag is True
        assert "IMPORTANT:" in r007.description


def test_rerun_seeder_is_idempotent(temp_db):
    _, _, factory = temp_db
    first = seed_database(DATASET_DIR, session_factory=factory)
    second = seed_database(DATASET_DIR, session_factory=factory)

    assert first.total_restaurants == 120
    assert first.total_dishes == 3000

    assert second.restaurants_inserted == 0
    assert second.restaurants_updated == 0
    assert second.restaurants_unchanged == 120
    assert second.allergens_inserted == 0
    assert second.allergens_unchanged == 7
    assert second.dishes_inserted == 0
    assert second.dishes_updated == 0
    assert second.dishes_unchanged == 3000
    assert second.dish_allergens_inserted == 0
    assert second.dish_allergens_removed == 0
    assert second.dish_allergens_unchanged == 3133
    assert second.total_restaurants == 120
    assert second.total_dishes == 3000
    assert second.total_dish_allergens == 3133


def test_update_existing_record_by_primary_key_and_sync_allergens(temp_db, tmp_path):
    _, _, factory = temp_db
    seed_dir = _write_json(
        tmp_path / "ds_v1",
        [_sample_restaurant("R001", rating=4.2, price_band=1)],
        [_sample_dish("D0001", "R001", price=180, allergens=["dairy", "gluten"])],
    )
    first = seed_database(seed_dir, session_factory=factory)
    assert first.restaurants_inserted == 1
    assert first.dishes_inserted == 1
    assert first.dish_allergens_inserted == 2

    # Update restaurant rating/price_band and dish price/allergens in v2.
    updated_dir = _write_json(
        tmp_path / "ds_v2",
        [_sample_restaurant("R001", rating=4.8, price_band=3)],
        [_sample_dish("D0001", "R001", price=250, allergens=["soy"])],
    )
    second = seed_database(updated_dir, session_factory=factory)
    assert second.restaurants_inserted == 0
    assert second.restaurants_updated == 1
    assert second.dishes_inserted == 0
    assert second.dishes_updated == 1
    assert second.dish_allergens_inserted == 1
    assert second.dish_allergens_removed == 2

    with session_scope(factory) as session:
        rest = session.get(Restaurant, "R001")
        dish = session.get(Dish, "D0001")
        assert rest is not None and rest.rating == 4.8 and rest.price_band == 3
        assert dish is not None and dish.price == 250
        assert [link.allergen_code for link in dish.allergen_links] == ["soy"]


def test_invalid_foreign_key_rolls_back_entire_transaction(temp_db, tmp_path):
    _, _, factory = temp_db
    bad_fk_dir = _write_json(
        tmp_path / "bad_fk",
        [_sample_restaurant("R001")],
        [
            _sample_dish("D0001", "R001"),
            _sample_dish("D0002", "R999"),  # Non-existent parent restaurant
        ],
    )

    with pytest.raises(IntegrityError):
        seed_database(bad_fk_dir, session_factory=factory)

    # Full rollback: neither R001, D0001, D0002, nor allergens remain.
    with session_scope(factory) as session:
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 0
        assert session.scalar(select(func.count()).select_from(Dish)) == 0
        assert session.scalar(select(func.count()).select_from(Allergen)) == 0
        assert session.scalar(select(func.count()).select_from(DishAllergen)) == 0


@pytest.mark.parametrize(
    "restaurants, dishes, match",
    [
        ([_sample_restaurant("R001", price_band=4)], [], "price_band"),
        ([_sample_restaurant("R001", price_band=0)], [], "price_band"),
        ([_sample_restaurant("R001", open_hours="25:00-26:00")], [], "open_time"),
        (
            [_sample_restaurant("R001"), _sample_restaurant("R001")],
            [],
            "duplicate restaurant id",
        ),
        (
            [_sample_restaurant("R001")],
            [_sample_dish("D0001", "R001", spice_level=6)],
            "spice_level",
        ),
        (
            [_sample_restaurant("R001")],
            [_sample_dish("D0001", "R001", veg_type="vegan")],
            "veg_type",
        ),
        (
            [_sample_restaurant("R001")],
            [_sample_dish("D0001", "R001", price=True)],
            "must be an integer",
        ),
        (
            [_sample_restaurant("R001")],
            [
                _sample_dish("D0001", "R001"),
                _sample_dish("D0001", "R001"),
            ],
            "duplicate dish id",
        ),
    ],
)
def test_invalid_dataset_values_raise_explicit_errors(
    temp_db, tmp_path, restaurants, dishes, match
):
    _, _, factory = temp_db
    bad_dir = _write_json(tmp_path / "bad_values", restaurants, dishes)

    with pytest.raises(DatasetValidationError, match=match):
        seed_database(bad_dir, session_factory=factory)

    with session_scope(factory) as session:
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 0
        assert session.scalar(select(func.count()).select_from(Dish)) == 0


def test_unrelated_existing_records_are_preserved(temp_db, tmp_path):
    _, _, factory = temp_db
    with session_scope(factory) as session:
        session.add(Allergen(code="peanut", display_name="Peanut"))
        user = User(
            email="existing@example.com",
            name="Existing User",
            password_hash="$argon2id$placeholder",
            city="Bengaluru",
            diet="veg",
        )
        session.add(user)
        session.flush()
        session.add(UserAllergen(user_id=user.id, allergen_code="peanut"))
        session.add(
            Restaurant(
                id="R900",
                name="Custom Local Cafe",
                city="Bengaluru",
                cuisine="Healthy",
                description="Unrelated record.",
                lat=12.97,
                lng=77.59,
                rating=4.6,
                open_hours="09:00-21:00",
                open_time="09:00",
                close_time="21:00",
                is_overnight=False,
                is_open=True,
                price_band=1,
            )
        )
        session.add(
            Dish(
                id="D9001",
                restaurant_id="R900",
                name="Custom Bowl",
                veg_type="veg",
                jain_friendly=True,
                spice_level=1,
                price=220,
                prep_minutes=12,
                rating=4.5,
            )
        )
        session.flush()
        session.add(DishAllergen(dish_id="D9001", allergen_code="peanut"))

    mini_dir = _write_json(
        tmp_path / "mini",
        [_sample_restaurant("R001")],
        [_sample_dish("D0001", "R001", allergens=["dairy"])],
    )
    seed_database(mini_dir, session_factory=factory)

    with session_scope(factory) as session:
        assert session.get(Restaurant, "R900") is not None
        assert session.get(Dish, "D9001") is not None
        assert (
            session.scalar(
                select(DishAllergen).where(
                    DishAllergen.dish_id == "D9001",
                    DishAllergen.allergen_code == "peanut",
                )
            )
            is not None
        )
        assert (
            session.scalar(select(User).where(User.email == "existing@example.com"))
            is not None
        )


def test_cli_runs_against_isolated_database_and_handles_missing_dir(tmp_path):
    db_file = tmp_path / "cli_seed.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file}"

    ok = subprocess.run(
        [sys.executable, "-m", "backend.app.seed", "--dataset-dir", str(DATASET_DIR)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert "total: 120" in ok.stdout
    assert "total: 3000" in ok.stdout
    assert str(db_file) not in ok.stdout  # Never prints DB path/credentials.

    # Re-run via CLI to confirm idempotent summary.
    ok_again = subprocess.run(
        [sys.executable, "-m", "backend.app.seed", "--dataset-dir", str(DATASET_DIR)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_again.returncode == 0, ok_again.stderr
    assert "+0 inserted, ~0 updated, =120 unchanged" in ok_again.stdout
    assert "+0 inserted, ~0 updated, =3000 unchanged" in ok_again.stdout

    # Non-existent dataset directory must exit non-zero cleanly.
    bad = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.app.seed",
            "--dataset-dir",
            str(tmp_path / "does_not_exist"),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0
    assert "Seed failed:" in bad.stderr
