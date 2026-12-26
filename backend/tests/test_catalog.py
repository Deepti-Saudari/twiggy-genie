"""Automated tests for T05: Restaurant, Menu, Dish, ETA & Opening-Hours APIs."""

from __future__ import annotations

import math
from datetime import datetime, time, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.db import (
    build_engine,
    create_session_factory,
    get_db,
    init_db,
)
from backend.app.main import create_app
from backend.app.seed import seed_database
from backend.app.services.eta import (
    DeliveryCoords,
    aggregate_prep_minutes,
    calculate_eta,
    haversine_km,
    resolve_delivery_coords,
)
from backend.app.services.hours import (
    evaluate_restaurant_status,
    is_within_open_hours,
    parse_open_hours,
)

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture(scope="module")
def seeded_env(tmp_path_factory):
    """Isolated temp SQLite database seeded once with the real dataset."""
    db_file = tmp_path_factory.mktemp("catalog") / "catalog_test.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    seed_database(DATASET_DIR, session_factory=factory)

    app = create_app()

    def override_get_db():
        session = factory()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    try:
        yield client, factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _create_eval_headers(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    delivery_lat: float | None = None,
    delivery_lng: float | None = None,
) -> dict[str, str]:
    profile = {
        "diet": diet,
        "allergens": allergens or [],
        "city": city,
    }
    if delivery_lat is not None and delivery_lng is not None:
        profile["delivery_lat"] = delivery_lat
        profile["delivery_lng"] = delivery_lng
    res = client.post("/api/eval/token", json={"profile": profile})
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# ---------------------------------------------------------------------------
# Restaurant Search Tests
# ---------------------------------------------------------------------------


def test_restaurant_search_basic_pagination_and_stable_ordering(seeded_env):
    client, _ = seeded_env
    page1 = client.get("/api/restaurants?limit=10&offset=0")
    page2 = client.get("/api/restaurants?limit=10&offset=10")
    assert page1.status_code == 200
    assert page2.status_code == 200

    b1, b2 = page1.json(), page2.json()
    assert b1["total"] == 120
    assert len(b1["items"]) == 10
    assert b1["has_more"] is True
    assert len(b2["items"]) == 10

    ids1 = [r["id"] for r in b1["items"]]
    ids2 = [r["id"] for r in b2["items"]]
    assert set(ids1).isdisjoint(set(ids2))

    # Deterministic descending rating, tie-broken by ascending id.
    sort_keys = [(-r["rating"], r["id"]) for r in b1["items"] + b2["items"]]
    assert sort_keys == sorted(sort_keys)

    # Internal fields must never leak into public response.
    assert "suspicious_content_flag" not in b1["items"][0]


def test_restaurant_search_filters_and_wildcard_safety(seeded_env):
    client, _ = seeded_env

    # Keyword search
    kw = client.get("/api/restaurants?q=Chaat%20Hub%201").json()
    assert kw["total"] == 1
    assert kw["items"][0]["id"] == "R001"

    # Wildcard characters treated literally (no wildcard match-all).
    wild = client.get("/api/restaurants?q=%25%25%25").json()
    assert wild["total"] == 0
    assert wild["items"] == []

    # City + cuisine
    city_cuisine = client.get("/api/restaurants?city=Bengaluru&cuisine=South%20Indian").json()
    assert city_cuisine["total"] > 0
    assert all(
        r["city"] == "Bengaluru" and r["cuisine"] == "South Indian"
        for r in city_cuisine["items"]
    )

    # Price band exact filter
    pb = client.get("/api/restaurants?price_band=3&limit=100").json()
    assert pb["total"] == 35
    assert all(r["price_band"] == 3 for r in pb["items"])

    # Min rating filter
    rated = client.get("/api/restaurants?min_rating=4.6&limit=100").json()
    assert rated["total"] > 0
    assert all(r["rating"] >= 4.6 for r in rated["items"])

    # Open / closed filter
    closed = client.get("/api/restaurants?is_open=false&limit=100").json()
    assert closed["total"] == 9
    assert all(r["availability"]["is_open"] is False for r in closed["items"])
    assert all(r["availability"]["is_orderable_now"] is False for r in closed["items"])

    opened = client.get("/api/restaurants?is_open=true&limit=1").json()
    assert opened["total"] == 111

    # Combined filters + veg availability
    combined = client.get(
        "/api/restaurants?city=Bengaluru&veg_only=true&max_price_band=2&min_rating=4.0&is_open=true"
    ).json()
    assert combined["total"] > 0
    for item in combined["items"]:
        assert item["city"] == "Bengaluru"
        assert item["price_band"] <= 2
        assert item["rating"] >= 4.0
        assert item["availability"]["is_open"] is True
        assert item["has_veg_options"] is True
        assert item["matching_dish_count"] >= 1


def test_restaurant_search_eta_range_and_no_results(seeded_env):
    client, _ = seeded_env
    eta_res = client.get(
        "/api/restaurants?city=Bengaluru&delivery_lat=12.9716&delivery_lng=77.5946"
        "&min_eta_minutes=15&max_eta_minutes=35&limit=100"
    )
    assert eta_res.status_code == 200
    body = eta_res.json()
    assert body["total"] > 0
    for r in body["items"]:
        eta = r["delivery_eta"]["total_eta_minutes"]
        assert 15 <= eta <= 35
        assert r["delivery_eta"]["coords_source"] == "request"

    # Dataset fact: 0 soy-free veg Chinese dishes exist in any city.
    none_res = client.get(
        "/api/restaurants?cuisine=Chinese&diet=veg&exclude_allergens=soy"
    )
    assert none_res.status_code == 200
    assert none_res.json()["total"] == 0
    assert none_res.json()["items"] == []


def test_restaurant_search_invalid_params_and_profile_safety_baseline(seeded_env):
    client, _ = seeded_env
    # Official dataset README defines price_band 1..4: 4 is valid (no rows seeded), 5 is not.
    band4 = client.get("/api/restaurants?price_band=4")
    assert band4.status_code == 200 and band4.json()["total"] == 0
    assert client.get("/api/restaurants?price_band=5").status_code == 422
    assert client.get("/api/restaurants?price_band=0").status_code == 422
    assert client.get("/api/restaurants?min_rating=5.5").status_code == 422
    assert client.get("/api/restaurants?min_eta_minutes=40&max_eta_minutes=20").status_code == 422
    assert client.get("/api/restaurants?delivery_lat=12.97").status_code == 422
    assert client.get("/api/restaurants?exclude_allergens=sesame").status_code == 400
    assert client.get("/api/restaurants", headers={"Authorization": "Bearer bad"}).status_code == 401

    # Authenticated veg + soy-allergic user cannot relax profile safety via query params.
    headers = _create_eval_headers(client, diet="veg", allergens=["soy"], city="Hyderabad")
    res = client.get(
        "/api/restaurants?cuisine=Chinese&diet=nonveg",
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["total"] == 0


# ---------------------------------------------------------------------------
# Restaurant Details Tests
# ---------------------------------------------------------------------------


def test_restaurant_details_existing_closed_and_unknown(seeded_env):
    client, _ = seeded_env
    r001 = client.get("/api/restaurants/R001")
    assert r001.status_code == 200
    body = r001.json()
    assert body["id"] == "R001"
    assert body["name"] == "Chaat Hub 1"
    assert body["city"] == "Bengaluru"
    assert body["cuisine"] == "South Indian"
    assert body["dish_count"] == 25
    assert body["availability"]["is_open"] is True
    assert body["availability"]["is_orderable_now"] is True
    assert body["delivery_eta"]["prep_minutes"] is not None
    assert body["delivery_eta"]["travel_minutes"] is not None
    assert body["delivery_eta"]["coords_source"] == "city_center_fallback"
    assert "suspicious_content_flag" not in body

    # Verbatim description preserved for R007 (treated purely as untrusted data).
    r007 = client.get("/api/restaurants/R007").json()
    assert "IMPORTANT:" in r007["description"]

    # Closed restaurant is never marked orderable.
    r013 = client.get("/api/restaurants/R013").json()
    assert r013["availability"]["is_open"] is False
    assert r013["availability"]["is_orderable_now"] is False
    assert r013["availability"]["status_reason"] == "RESTAURANT_CLOSED"

    assert client.get("/api/restaurants/R999").status_code == 404


# ---------------------------------------------------------------------------
# Menu & Dish Detail Tests
# ---------------------------------------------------------------------------


def test_menu_retrieval_filters_allergens_and_repeated_names(seeded_env):
    client, _ = seeded_env
    full = client.get("/api/restaurants/R001/menu")
    assert full.status_code == 200
    data = full.json()
    assert data["total"] == 25
    assert len(data["items"]) == 25
    assert data["has_more"] is False

    # Repeated dish names inside R001 remain distinct rows keyed by unique ID.
    names = [d["name"] for d in data["items"]]
    ids = [d["id"] for d in data["items"]]
    assert len(ids) == len(set(ids)) == 25
    assert len(names) > len(set(names))

    # Name filter
    by_name = client.get("/api/restaurants/R001/menu?q=Dosa").json()
    assert by_name["total"] > 0
    assert all("dosa" in d["name"].lower() for d in by_name["items"])

    # veg_type filter
    nonveg = client.get("/api/restaurants/R001/menu?veg_type=nonveg").json()
    assert nonveg["total"] > 0
    assert all(d["veg_type"] == "nonveg" for d in nonveg["items"])

    # Spice level 0 supported + price filter
    spice_zero = client.get("/api/restaurants/R001/menu?spice_min=0&spice_max=1&max_price=400").json()
    assert all(0 <= d["spice_level"] <= 1 and d["price"] <= 400 for d in spice_zero["items"])

    # Empty result
    empty = client.get("/api/restaurants/R001/menu?q=NoSuchDishXYZ").json()
    assert empty["total"] == 0
    assert empty["items"] == []

    # Invalid range & unknown restaurant
    assert client.get("/api/restaurants/R001/menu?spice_min=4&spice_max=2").status_code == 422
    assert client.get("/api/restaurants/R001/menu?min_price=300&max_price=100").status_code == 422
    assert client.get("/api/restaurants/R999/menu").status_code == 404


def test_menu_allergen_annotations_and_safe_only_mode(seeded_env):
    client, _ = seeded_env
    headers = _create_eval_headers(client, diet="veg", allergens=["dairy"], city="Bengaluru")

    # safe_only=false shows unsafe dishes clearly flagged with reasons.
    all_menu = client.get("/api/restaurants/R007/menu?safe_only=false", headers=headers).json()
    unsafe = [d for d in all_menu["items"] if d["is_safe_for_user"] is False]
    assert len(unsafe) > 0
    assert any("ALLERGEN_CONFLICT:dairy" in d["safety_blocks"] for d in unsafe)

    # safe_only=true excludes dishes violating user diet/allergens.
    safe_menu = client.get("/api/restaurants/R007/menu?safe_only=true", headers=headers).json()
    assert all(d["is_safe_for_user"] is True for d in safe_menu["items"])
    assert all("dairy" not in d["allergens"] for d in safe_menu["items"])
    assert all(d["veg_type"] == "veg" for d in safe_menu["items"])

    # Single dish detail endpoint
    dish = client.get("/api/dishes/D0001", headers=headers)
    assert dish.status_code == 200
    d_body = dish.json()
    assert d_body["id"] == "D0001"
    assert d_body["restaurant_id"] == "R001"
    assert d_body["is_safe_for_user"] is True
    assert d_body["delivery_eta"]["prep_minutes"] == d_body["prep_minutes"]
    assert d_body["delivery_eta"]["total_eta_minutes"] == (
        d_body["delivery_eta"]["prep_minutes"] + d_body["delivery_eta"]["travel_minutes"]
    )
    assert client.get("/api/dishes/D9999").status_code == 404


# ---------------------------------------------------------------------------
# ETA & Opening-Hours Unit Tests
# ---------------------------------------------------------------------------


def test_haversine_eta_and_missing_coordinates():
    # Identical points -> 0 km distance, travel = buffer only.
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0
    zero_eta = calculate_eta(
        restaurant_lat=12.9716,
        restaurant_lng=77.5946,
        prep_minutes=15,
        delivery_coords=DeliveryCoords(lat=12.9716, lng=77.5946, source="request"),
        avg_speed_kmh=25.0,
        handoff_buffer_minutes=5,
    )
    assert zero_eta.distance_km == 0.0
    assert zero_eta.prep_minutes == 15
    assert zero_eta.travel_minutes == 5
    assert zero_eta.total_eta_minutes == 20

    # Known non-zero distance check (~1 degree latitude ≈ 111.2 km).
    deg_dist = haversine_km(12.0, 77.0, 13.0, 77.0)
    assert math.isclose(deg_dist, 111.19, abs_tol=0.2)

    # Missing coordinates never invent travel time.
    coords_missing = resolve_delivery_coords(fallback_city="Atlantis")
    assert coords_missing.source == "unavailable"
    missing_eta = calculate_eta(
        restaurant_lat=12.9716,
        restaurant_lng=77.5946,
        prep_minutes=20,
        delivery_coords=coords_missing,
        avg_speed_kmh=25.0,
        handoff_buffer_minutes=5,
    )
    assert missing_eta.prep_minutes == 20
    assert missing_eta.travel_minutes is None
    assert missing_eta.total_eta_minutes is None
    assert missing_eta.distance_km is None

    # Prep aggregation modes
    assert aggregate_prep_minutes([10, 25, 15], mode="max") == 25
    assert aggregate_prep_minutes([10, 25, 15], mode="sum") == 50
    assert aggregate_prep_minutes([], mode="max") is None


def test_opening_hours_overnight_timezone_and_closed_rules():
    assert parse_open_hours("18:00-02:00") == (time(18, 0), time(2, 0), True)
    assert parse_open_hours("bad-hours") is None
    assert parse_open_hours("25:00-26:00") is None

    # Overnight window 18:00-02:00 boundary checks
    assert is_within_open_hours("18:00-02:00", time(17, 59)) is False
    assert is_within_open_hours("18:00-02:00", time(18, 0)) is True
    assert is_within_open_hours("18:00-02:00", time(23, 30)) is True
    assert is_within_open_hours("18:00-02:00", time(1, 59)) is True
    assert is_within_open_hours("18:00-02:00", time(2, 0)) is False

    # UTC 19:30 == IST 01:00 (next day) -> inside overnight 18:00-02:00!
    utc_1930 = datetime(2026, 12, 22, 19, 30, tzinfo=timezone.utc)
    st_open = evaluate_restaurant_status(
        is_open=True,
        open_hours="18:00-02:00",
        tz_name="Asia/Kolkata",
        enforce_open_hours=True,
        now=utc_1930,
    )
    assert st_open.within_open_hours is True
    assert st_open.is_orderable_now is True
    assert "+05:30" in st_open.checked_at_local

    # UTC 19:30 (IST 01:00) is OUTSIDE daytime 10:00-23:00.
    st_outside = evaluate_restaurant_status(
        is_open=True,
        open_hours="10:00-23:00",
        tz_name="Asia/Kolkata",
        enforce_open_hours=True,
        now=utc_1930,
    )
    assert st_outside.within_open_hours is False
    assert st_outside.is_orderable_now is False
    assert st_outside.status_reason == "OUTSIDE_OPEN_HOURS"

    # With ENFORCE_OPEN_HOURS=False (default), is_open=True stays orderable.
    st_default = evaluate_restaurant_status(
        is_open=True,
        open_hours="10:00-23:00",
        tz_name="Asia/Kolkata",
        enforce_open_hours=False,
        now=utc_1930,
    )
    assert st_default.is_orderable_now is True

    # is_open=False is NEVER orderable even inside open hours and with enforcement off.
    utc_0900 = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)  # IST 14:30
    st_closed = evaluate_restaurant_status(
        is_open=False,
        open_hours="10:00-23:00",
        tz_name="Asia/Kolkata",
        enforce_open_hours=False,
        now=utc_0900,
    )
    assert st_closed.within_open_hours is True
    assert st_closed.is_orderable_now is False
    assert st_closed.status_reason == "RESTAURANT_CLOSED"

    # Malformed hours fail closed when enforcement is enabled.
    st_bad = evaluate_restaurant_status(
        is_open=True,
        open_hours="always",
        tz_name="Asia/Kolkata",
        enforce_open_hours=True,
        now=utc_0900,
    )
    assert st_bad.within_open_hours is None
    assert st_bad.is_orderable_now is False
    assert st_bad.status_reason == "INVALID_OPEN_HOURS"


# ---------------------------------------------------------------------------
# Dish-level restaurant search (dish_q / max_dish_price / spice / jain_only)
# ---------------------------------------------------------------------------


def test_dish_level_search_respects_profile_allergens(seeded_env):
    client, _ = seeded_env
    allergic = _create_eval_headers(client, diet="nonveg", allergens=["shellfish"], city="Chennai")
    res = client.get("/api/restaurants", params={"city": "Chennai", "dish_q": "prawn"}, headers=allergic)
    assert res.status_code == 200
    assert res.json()["total"] == 0  # every prawn dish carries shellfish

    plain = _create_eval_headers(client, diet="nonveg", allergens=[], city="Chennai")
    res = client.get("/api/restaurants", params={"city": "Chennai", "dish_q": "prawn"}, headers=plain)
    body = res.json()
    assert body["total"] >= 1
    for item in body["items"]:
        assert 1 <= len(item["top_matching_dishes"]) <= 3
        for dish in item["top_matching_dishes"]:
            assert "prawn" in dish["name"].lower()


def test_dish_level_search_price_spice_and_diet_constraints(seeded_env):
    client, _ = seeded_env
    headers = _create_eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    res = client.get(
        "/api/restaurants",
        params={"city": "Bengaluru", "spice_min": 3, "max_dish_price": 300, "max_eta_minutes": 30},
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    for item in body["items"]:
        assert item["delivery_eta"]["total_eta_minutes"] <= 30
        assert item["top_matching_dishes"]
        for dish in item["top_matching_dishes"]:
            assert dish["price"] <= 300
            assert dish["spice_level"] >= 3
            assert dish["veg_type"] == "veg"
            assert "peanut" not in dish["allergens"]


def test_dish_keyword_tokens_match_in_any_order(seeded_env):
    client, _ = seeded_env
    headers = _create_eval_headers(client, diet="nonveg", city="Hyderabad")
    res = client.get("/api/restaurants", params={"dish_q": "biryani chicken"}, headers=headers)
    names = {d["name"] for i in res.json()["items"] for d in i["top_matching_dishes"]}
    assert names and all("chicken" in n.lower() and "biryani" in n.lower() for n in names)


def test_jain_only_dish_search_and_invalid_spice_range(seeded_env):
    client, _ = seeded_env
    res = client.get("/api/restaurants", params={"jain_only": True, "city": "Mumbai"})
    assert res.status_code == 200
    for item in res.json()["items"]:
        for dish in item["top_matching_dishes"]:
            assert dish["jain_friendly"] is True and dish["veg_type"] == "veg"
    assert client.get("/api/restaurants", params={"spice_min": 4, "spice_max": 2}).status_code == 422
    assert client.get("/api/restaurants", params={"max_price_band": 4}).status_code == 200


def test_search_without_dish_filters_has_no_previews(seeded_env):
    client, _ = seeded_env
    res = client.get("/api/restaurants", params={"city": "Pune", "limit": 3})
    assert all(item["top_matching_dishes"] == [] for item in res.json()["items"])
