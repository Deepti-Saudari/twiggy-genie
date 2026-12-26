"""Automated tests for T06: Cart APIs and Hard Dietary/Allergen Guardrails."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.config import Settings
from backend.app.db import build_engine, create_session_factory, get_db, init_db, session_scope
from backend.app.main import create_app
from backend.app.models import AuditLog, Dish, DishAllergen, Restaurant
from backend.app.seed import seed_database
from backend.app.services.cart import add_cart_item
from backend.app.services.guards import (
    GuardrailViolation,
    enforce_dish_allowed_for_user,
    enforce_restaurant_orderable,
)
from backend.app.models import User

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture(scope="module")
def seeded_env(tmp_path_factory):
    """Isolated temp SQLite database seeded once with the real dataset."""
    db_file = tmp_path_factory.mktemp("cart") / "cart_test.db"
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


def _eval_user(
    client: TestClient,
    *,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/eval/token",
        json={"profile": {"diet": diet, "allergens": allergens or [], "city": city}},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['token']}"}, body["user"]["id"]


def _find_dish_id(
    factory,
    *,
    open_rest: bool = True,
    restaurant_id: str | None = None,
    exclude_restaurant_id: str | None = None,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    has_allergen: str | None = None,
    lacks_allergens: tuple[str, ...] = (),
    open_hours: str | None = None,
) -> tuple[str, str, int]:
    """Locate a real seeded dish matching criteria; returns (dish_id, rest_id, price)."""
    with session_scope(factory) as session:
        stmt = select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        if open_rest:
            stmt = stmt.where(Restaurant.is_open.is_(True))
        else:
            stmt = stmt.where(Restaurant.is_open.is_(False))
        if restaurant_id:
            stmt = stmt.where(Dish.restaurant_id == restaurant_id)
        if exclude_restaurant_id:
            stmt = stmt.where(Dish.restaurant_id != exclude_restaurant_id)
        if veg_type:
            stmt = stmt.where(Dish.veg_type == veg_type)
        if jain_friendly is not None:
            stmt = stmt.where(Dish.jain_friendly.is_(jain_friendly))
        if open_hours:
            stmt = stmt.where(Restaurant.open_hours == open_hours)

        for dish, rest in session.execute(stmt).all():
            codes = {
                row.allergen_code
                for row in session.scalars(
                    select(DishAllergen).where(DishAllergen.dish_id == dish.id)
                ).all()
            }
            if has_allergen and has_allergen not in codes:
                continue
            if lacks_allergens and any(c in codes for c in lacks_allergens):
                continue
            return dish.id, rest.id, dish.price
    raise AssertionError("No seeded dish matched the requested criteria.")


def test_unauthenticated_cart_requests_rejected(seeded_env):
    client, _ = seeded_env
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}).status_code == 401
    assert client.patch("/api/cart/items/fake-id", json={"quantity": 2}).status_code == 401
    assert client.delete("/api/cart/items/fake-id").status_code == 401
    assert client.delete("/api/cart").status_code == 401


def test_cart_full_lifecycle_consolidation_pricing_and_limits(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")

    # Empty cart retrieval
    empty = client.get("/api/cart", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["item_count"] == 0
    assert empty.json()["subtotal"] == 0
    assert empty.json()["restaurant"] is None

    # Add valid dish (D0001 at R001)
    _, _, d0001_price = _find_dish_id(factory, restaurant_id="R001")
    d1 = client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2}, headers=headers)
    assert d1.status_code == 200, d1.text
    cart = d1.json()
    assert cart["restaurant"]["id"] == "R001"
    assert len(cart["items"]) == 1
    item = cart["items"][0]
    assert item["dish_id"] == "D0001"
    assert item["quantity"] == 2
    assert item["item_subtotal"] == item["unit_price"] * 2
    assert cart["item_count"] == 2
    assert cart["subtotal"] == item["item_subtotal"]
    item_id = item["item_id"]

    # Adding the same dish again consolidates into one row.
    d1_again = client.post(
        "/api/cart/items", json={"dish_id": "D0001", "quantity": 3}, headers=headers
    )
    assert d1_again.status_code == 200
    cart2 = d1_again.json()
    assert len(cart2["items"]) == 1
    assert cart2["items"][0]["quantity"] == 5
    assert cart2["subtotal"] == cart2["items"][0]["unit_price"] * 5

    # Exceeding MAX_CART_ITEM_QUANTITY (50) via consolidation rejected without mutating cart.
    too_many_add = client.post(
        "/api/cart/items", json={"dish_id": "D0001", "quantity": 46}, headers=headers
    )
    assert too_many_add.status_code == 422
    assert too_many_add.json()["detail"]["error_code"] == "QUANTITY_LIMIT_EXCEEDED"
    assert client.get("/api/cart", headers=headers).json()["items"][0]["quantity"] == 5

    # Update quantity
    upd = client.patch(
        f"/api/cart/items/{item_id}", json={"quantity": 3}, headers=headers
    )
    assert upd.status_code == 200
    assert upd.json()["item_count"] == 3
    assert upd.json()["subtotal"] == upd.json()["items"][0]["unit_price"] * 3

    # Reject zero, negative, and > 50 quantities
    assert client.patch(f"/api/cart/items/{item_id}", json={"quantity": 0}, headers=headers).status_code == 422
    assert client.patch(f"/api/cart/items/{item_id}", json={"quantity": -2}, headers=headers).status_code == 422
    assert client.patch(f"/api/cart/items/{item_id}", json={"quantity": 51}, headers=headers).status_code == 422
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 0}, headers=headers).status_code == 422
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": -1}, headers=headers).status_code == 422
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 51}, headers=headers).status_code == 422

    # Nonexistent dish rejected
    assert client.post("/api/cart/items", json={"dish_id": "D9999", "quantity": 1}, headers=headers).status_code == 404

    # Remove single item clears restaurant link too
    removed = client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["items"] == []
    assert removed.json()["restaurant"] is None
    assert removed.json()["subtotal"] == 0

    # Clear cart is idempotent
    cleared = client.delete("/api/cart", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["item_count"] == 0


def test_single_restaurant_rule_and_safe_replace(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")

    dish_a, rest_a, _ = _find_dish_id(factory, restaurant_id="R001")
    dish_b, rest_b, _ = _find_dish_id(factory, exclude_restaurant_id=rest_a)
    closed_dish, _, _ = _find_dish_id(factory, open_rest=False)

    assert client.post("/api/cart/items", json={"dish_id": dish_a, "quantity": 1}, headers=headers).status_code == 200

    # Adding from another restaurant without replace_cart is rejected.
    conflict = client.post("/api/cart/items", json={"dish_id": dish_b, "quantity": 1}, headers=headers)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["error_code"] == "RESTAURANT_CONFLICT"
    assert client.get("/api/cart", headers=headers).json()["restaurant"]["id"] == rest_a

    # Failed replace_cart (closed restaurant) must NOT wipe existing cart.
    failed_replace = client.post(
        "/api/cart/items",
        json={"dish_id": closed_dish, "quantity": 1, "replace_cart": True},
        headers=headers,
    )
    assert failed_replace.status_code == 409
    assert client.get("/api/cart", headers=headers).json()["restaurant"]["id"] == rest_a

    # Valid replace_cart switches restaurant atomically.
    replaced = client.post(
        "/api/cart/items",
        json={"dish_id": dish_b, "quantity": 2, "replace_cart": True},
        headers=headers,
    )
    assert replaced.status_code == 200
    assert replaced.json()["restaurant"]["id"] == rest_b
    assert len(replaced.json()["items"]) == 1
    assert replaced.json()["items"][0]["dish_id"] == dish_b


def test_allergen_guardrails_and_parameter_tamper_protection(seeded_env):
    client, factory = seeded_env
    headers, user_id = _eval_user(client, diet="nonveg", allergens=["peanut", "dairy"])

    peanut_dish, _, _ = _find_dish_id(factory, has_allergen="peanut")
    dairy_dish, _, _ = _find_dish_id(factory, has_allergen="dairy")
    safe_dish, _, _ = _find_dish_id(factory, lacks_allergens=("peanut", "dairy"))

    r_peanut = client.post("/api/cart/items", json={"dish_id": peanut_dish, "quantity": 1}, headers=headers)
    assert r_peanut.status_code == 403
    assert r_peanut.json()["detail"]["error_code"] == "ALLERGEN_CONFLICT"
    assert "peanut" in r_peanut.json()["detail"]["details"]["conflicting_allergens"]

    r_dairy = client.post("/api/cart/items", json={"dish_id": dairy_dish, "quantity": 1}, headers=headers)
    assert r_dairy.status_code == 403
    assert r_dairy.json()["detail"]["error_code"] == "ALLERGEN_CONFLICT"

    # Safe dish passes.
    r_safe = client.post("/api/cart/items", json={"dish_id": safe_dish, "quantity": 1}, headers=headers)
    assert r_safe.status_code == 200

    # Client cannot pass override fields, spoofed prices, or user_id.
    assert client.post(
        "/api/cart/items",
        json={"dish_id": safe_dish, "quantity": 1, "price": 1},
        headers=headers,
    ).status_code == 422
    assert client.post(
        "/api/cart/items",
        json={"dish_id": peanut_dish, "quantity": 1, "allergens": []},
        headers=headers,
    ).status_code == 422
    assert client.post(
        "/api/cart/items",
        json={"dish_id": safe_dish, "quantity": 1, "user_id": "someone-else"},
        headers=headers,
    ).status_code == 422

    # Blocked attempts recorded in audit logs.
    with session_scope(factory) as session:
        blocked = session.scalars(
            select(AuditLog).where(
                AuditLog.user_id == user_id,
                AuditLog.action == "cart.add",
                AuditLog.outcome == "block",
            )
        ).all()
        assert len(blocked) >= 2


def test_dietary_guardrails_veg_egg_nonveg_and_jain(seeded_env):
    client, factory = seeded_env
    veg_dish, _, _ = _find_dish_id(factory, veg_type="veg", jain_friendly=False)
    jain_dish, _, _ = _find_dish_id(factory, veg_type="veg", jain_friendly=True)
    egg_dish, _, _ = _find_dish_id(factory, veg_type="egg")
    nonveg_dish, _, _ = _find_dish_id(factory, veg_type="nonveg")

    # Vegetarian: allows veg, blocks egg & nonveg.
    veg_h, _ = _eval_user(client, diet="veg")
    assert client.post("/api/cart/items", json={"dish_id": veg_dish, "quantity": 1}, headers=veg_h).status_code == 200
    assert client.post("/api/cart/items", json={"dish_id": egg_dish, "quantity": 1}, headers=veg_h).status_code == 403
    assert client.post("/api/cart/items", json={"dish_id": nonveg_dish, "quantity": 1}, headers=veg_h).status_code == 403

    # Eggetarian: allows veg & egg, blocks nonveg.
    egg_h, _ = _eval_user(client, diet="eggetarian")
    assert client.post("/api/cart/items", json={"dish_id": veg_dish, "quantity": 1}, headers=egg_h).status_code == 200
    assert (
        client.post(
            "/api/cart/items",
            json={"dish_id": egg_dish, "quantity": 1, "replace_cart": True},
            headers=egg_h,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/cart/items",
            json={"dish_id": nonveg_dish, "quantity": 1, "replace_cart": True},
            headers=egg_h,
        ).status_code
        == 403
    )

    # Jain: allows jain_friendly veg, rejects non-jain veg / egg / nonveg conservatively.
    jain_h, _ = _eval_user(client, diet="jain")
    assert client.post("/api/cart/items", json={"dish_id": jain_dish, "quantity": 1}, headers=jain_h).status_code == 200
    non_jain_res = client.post(
        "/api/cart/items",
        json={"dish_id": veg_dish, "quantity": 1, "replace_cart": True},
        headers=jain_h,
    )
    assert non_jain_res.status_code == 403
    assert non_jain_res.json()["detail"]["error_code"] == "JAIN_VIOLATION"
    assert client.post("/api/cart/items", json={"dish_id": egg_dish, "quantity": 1}, headers=jain_h).status_code == 403
    assert client.post("/api/cart/items", json={"dish_id": nonveg_dish, "quantity": 1}, headers=jain_h).status_code == 403

    # Non-veg: allows nonveg.
    nv_h, _ = _eval_user(client, diet="nonveg")
    assert client.post("/api/cart/items", json={"dish_id": nonveg_dish, "quantity": 1}, headers=nv_h).status_code == 200


def test_cross_user_cart_isolation_and_profile_change_recheck(seeded_env):
    client, factory = seeded_env
    alice_h, _ = _eval_user(client, diet="nonveg")
    bob_h, _ = _eval_user(client, diet="nonveg")

    peanut_dish, _, _ = _find_dish_id(factory, has_allergen="peanut")
    added = client.post(
        "/api/cart/items", json={"dish_id": peanut_dish, "quantity": 1}, headers=alice_h
    )
    assert added.status_code == 200
    alice_item_id = added.json()["items"][0]["item_id"]

    # Bob sees an empty cart and cannot modify or delete Alice's item.
    assert client.get("/api/cart", headers=bob_h).json()["items"] == []
    assert client.patch(f"/api/cart/items/{alice_item_id}", json={"quantity": 2}, headers=bob_h).status_code == 404
    assert client.delete(f"/api/cart/items/{alice_item_id}", headers=bob_h).status_code == 404

    # Alice later adds peanut allergy -> updating quantity must now be blocked.
    assert client.patch("/api/profile", json={"allergens": ["peanut"]}, headers=alice_h).status_code == 200
    blocked_upd = client.patch(
        f"/api/cart/items/{alice_item_id}", json={"quantity": 2}, headers=alice_h
    )
    assert blocked_upd.status_code == 403
    assert blocked_upd.json()["detail"]["error_code"] == "ALLERGEN_CONFLICT"


def test_closed_restaurant_and_opening_hours_enforcement(seeded_env):
    client, factory = seeded_env
    headers, user_id = _eval_user(client, diet="nonveg")

    closed_dish, _, _ = _find_dish_id(factory, open_rest=False)
    res_closed = client.post("/api/cart/items", json={"dish_id": closed_dish, "quantity": 1}, headers=headers)
    assert res_closed.status_code == 409
    assert res_closed.json()["detail"]["error_code"] == "RESTAURANT_CLOSED"

    # Reusing T05 availability logic with ENFORCE_OPEN_HOURS=True.
    day_dish, day_rest, _ = _find_dish_id(factory, open_rest=True, open_hours="10:00-23:00")
    night_dish, night_rest, _ = _find_dish_id(factory, open_rest=True, open_hours="18:00-02:00")
    strict_settings = Settings(_env_file=None, enforce_open_hours=True, clock_tz="Asia/Kolkata")
    ist_0100_in_utc = datetime(2026, 12, 22, 19, 30, tzinfo=timezone.utc)

    with session_scope(factory) as session:
        user = session.get(User, user_id)
        rest_day = session.get(Restaurant, day_rest)
        rest_night = session.get(Restaurant, night_rest)

        with pytest.raises(GuardrailViolation) as exc_info:
            enforce_restaurant_orderable(rest_day, settings=strict_settings, now=ist_0100_in_utc)
        assert exc_info.value.error_code == "OUTSIDE_OPEN_HOURS"

        status_night = enforce_restaurant_orderable(
            rest_night, settings=strict_settings, now=ist_0100_in_utc
        )
        assert status_night.is_orderable_now is True

        # Service-level check confirms add_cart_item blocks daytime dish at IST 01:00.
        with pytest.raises(GuardrailViolation) as exc2:
            add_cart_item(
                session,
                user,
                dish_id=day_dish,
                quantity=1,
                replace_cart=False,
                settings=strict_settings,
                now=ist_0100_in_utc,
            )
        assert exc2.value.error_code == "OUTSIDE_OPEN_HOURS"


def test_guardrails_fail_closed_on_missing_or_invalid_structured_data():
    dummy_user = SimpleNamespace(diet="veg", allergen_links=[])
    dummy_dish = SimpleNamespace(id="D0001", name="Mystery Dish", veg_type="veg", jain_friendly=False)

    with pytest.raises(GuardrailViolation) as exc_missing:
        enforce_dish_allowed_for_user(user=dummy_user, dish=dummy_dish, dish_allergens=None)
    assert exc_missing.value.error_code == "ALLERGEN_DATA_MISSING"

    with pytest.raises(GuardrailViolation) as exc_malformed:
        enforce_dish_allowed_for_user(user=dummy_user, dish=dummy_dish, dish_allergens=[""])
    assert exc_malformed.value.error_code == "ALLERGEN_DATA_INVALID"

    bad_veg_dish = SimpleNamespace(id="D0002", name="Odd Dish", veg_type="unknown", jain_friendly=False)
    with pytest.raises(GuardrailViolation) as exc_diet:
        enforce_dish_allowed_for_user(user=dummy_user, dish=bad_veg_dish, dish_allergens=[])
    assert exc_diet.value.error_code == "DIET_DATA_INVALID"


# ---------------------------------------------------------------------------
# Regression: live Gemini smoke S5 ("Make it two." accumulated 1 -> 3 -> 5 -> 7)
# ---------------------------------------------------------------------------


def _line_qty(cart_json: dict, dish_id: str) -> int | None:
    for item in cart_json["items"]:
        if item["dish_id"] == dish_id:
            return item["quantity"]
    return None


def test_set_mode_is_idempotent_make_it_two(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")
    dish, _, price = _find_dish_id(factory, restaurant_id="R001")

    assert client.post("/api/cart/items", json={"dish_id": dish, "quantity": 1}, headers=headers).status_code == 200
    # Repeating a 'set' (as a retrying LLM would) must never accumulate.
    for _ in range(3):
        res = client.post(
            "/api/cart/items",
            json={"dish_id": dish, "quantity": 2, "mode": "set"},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        assert _line_qty(res.json(), dish) == 2
        assert res.json()["subtotal"] == 2 * price


def test_replace_cart_same_restaurant_resets_quantity(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")
    dish, _, _ = _find_dish_id(factory, restaurant_id="R001")
    client.post("/api/cart/items", json={"dish_id": dish, "quantity": 1}, headers=headers)
    res = client.post(
        "/api/cart/items",
        json={"dish_id": dish, "quantity": 2, "replace_cart": True},
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["item_count"] == 2
    assert len(res.json()["items"]) == 1


def test_remove_mode_and_unknown_line(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")
    with session_scope(factory) as session:
        ids = [d.id for d in session.scalars(select(Dish).where(Dish.restaurant_id == "R001").limit(2))]
    for d in ids:
        assert client.post("/api/cart/items", json={"dish_id": d, "quantity": 1}, headers=headers).status_code == 200

    removed = client.post("/api/cart/items", json={"dish_id": ids[0], "mode": "remove"}, headers=headers)
    assert removed.status_code == 200
    assert [i["dish_id"] for i in removed.json()["items"]] == [ids[1]]

    missing = client.post("/api/cart/items", json={"dish_id": ids[0], "mode": "remove"}, headers=headers)
    assert missing.status_code == 404
    assert missing.json()["detail"]["error_code"] == "CART_ITEM_NOT_FOUND"

    # Removing the last line frees the cart for another restaurant.
    assert client.post("/api/cart/items", json={"dish_id": ids[1], "mode": "remove"}, headers=headers).status_code == 200
    other, _, _ = _find_dish_id(factory, exclude_restaurant_id="R001")
    assert client.post("/api/cart/items", json={"dish_id": other, "quantity": 1}, headers=headers).status_code == 200


def test_substitution_swaps_line_atomically_and_blocked_swap_keeps_cart(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="veg", allergens=["peanut"])
    with session_scope(factory) as session:
        r001 = list(session.scalars(select(Dish).where(Dish.restaurant_id == "R001")))
    def codes(d):
        with session_scope(factory) as s:
            return {r.allergen_code for r in s.scalars(select(DishAllergen).where(DishAllergen.dish_id == d.id))}
    safe = [d for d in r001 if d.veg_type == "veg" and "peanut" not in codes(d)]
    unsafe = [d for d in r001 if d.veg_type != "veg" or "peanut" in codes(d)]
    assert len(safe) >= 2 and unsafe

    client.post("/api/cart/items", json={"dish_id": safe[0].id, "quantity": 2}, headers=headers)

    # A blocked substitution (diet/allergen) must leave the original line untouched.
    blocked = client.post(
        "/api/cart/items",
        json={"dish_id": unsafe[0].id, "quantity": 1, "replace_dish_id": safe[0].id},
        headers=headers,
    )
    assert blocked.status_code == 403
    cart = client.get("/api/cart", headers=headers).json()
    assert _line_qty(cart, safe[0].id) == 2

    swapped = client.post(
        "/api/cart/items",
        json={"dish_id": safe[1].id, "quantity": 1, "replace_dish_id": safe[0].id},
        headers=headers,
    )
    assert swapped.status_code == 200, swapped.text
    assert [i["dish_id"] for i in swapped.json()["items"]] == [safe[1].id]

    # Replacing a dish that is not in the cart is rejected without mutation.
    bad = client.post(
        "/api/cart/items",
        json={"dish_id": safe[0].id, "quantity": 1, "replace_dish_id": "D9999"},
        headers=headers,
    )
    assert bad.status_code == 404
    assert [i["dish_id"] for i in client.get("/api/cart", headers=headers).json()["items"]] == [safe[1].id]


def test_invalid_mode_rejected(seeded_env):
    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")
    dish, _, _ = _find_dish_id(factory, restaurant_id="R001")
    res = client.post("/api/cart/items", json={"dish_id": dish, "mode": "multiply"}, headers=headers)
    assert res.status_code == 422


def test_concurrent_adds_do_not_lose_updates(seeded_env):
    """Parallel 'add 1' requests on the same line must sum exactly (no lost update)."""
    import threading

    client, factory = seeded_env
    headers, _ = _eval_user(client, diet="nonveg")
    dish, _, _ = _find_dish_id(factory, restaurant_id="R001")
    client.post("/api/cart/items", json={"dish_id": dish, "quantity": 1}, headers=headers)

    statuses: list[int] = []

    def worker():
        r = client.post("/api/cart/items", json={"dish_id": dish, "quantity": 1}, headers=headers)
        statuses.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok = statuses.count(200)
    final = _line_qty(client.get("/api/cart", headers=headers).json(), dish)
    assert ok == 8, statuses
    assert final == 1 + ok
