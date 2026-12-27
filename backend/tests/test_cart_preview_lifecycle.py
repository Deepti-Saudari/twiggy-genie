"""Cart <-> order-preview lifecycle: any cart change makes earlier previews unusable.

Regression for the production report "add items -> preview -> clear cart -> the old
preview is still treated as current". The backend is the source of truth:

- every successful cart change (add, set/remove, quantity update, line delete, clear)
  invalidates the user's pending confirmation IDs in the same transaction;
- ``place_order`` rejects such an ID with ``CART_CHANGED`` even if the cart later
  returns to an identical state, and with ``CONFIRMATION_INVALID`` when a newer
  preview replaced it;
- a cart change that is *blocked* by a guardrail changes nothing, so it leaves the
  preview valid;
- Genie's per-turn "pending preview" (recovered from chat history) is dropped once
  the database says its confirmation is no longer pending.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.agent.confirmation import PendingPreviewState
from backend.app.agent.orchestrator import _pending_preview_still_valid
from backend.app.db import (
    build_engine,
    create_session_factory,
    get_db,
    init_db,
    session_scope,
)
from backend.app.main import create_app
from backend.app.models import Dish, Order, OrderConfirmation, User
from backend.app.seed import seed_database

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture()
def env(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'lifecycle.db'}")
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
    try:
        yield TestClient(app), factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _user(client: TestClient, diet: str = "nonveg") -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/eval/token",
        json={"profile": {"diet": diet, "allergens": [], "city": "Bengaluru"}},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['token']}"}, body["user"]["id"]


def _two_dishes_same_restaurant(factory, veg_type: str | None = None) -> tuple[str, str]:
    """Two dishes from D0001's restaurant (like Masala Dosa + Medu Vada from one place)."""
    with session_scope(factory) as s:
        first = s.get(Dish, "D0001")
        stmt = select(Dish.id).where(
            Dish.restaurant_id == first.restaurant_id, Dish.id != first.id
        )
        if veg_type:
            stmt = stmt.where(Dish.veg_type == veg_type)
        second = s.scalars(stmt.order_by(Dish.id)).first()
        assert second is not None
        return first.id, second


def _add(client, headers, dish_id, qty=1):
    res = client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": qty}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _preview(client, headers) -> str:
    res = client.post("/api/orders/preview", json={}, headers=headers)
    assert res.status_code == 200, res.text
    cid = res.json()["confirmation_id"]
    assert cid and cid.startswith("cnf_")
    return cid


def _status(factory, cid: str) -> str:
    with session_scope(factory) as s:
        return s.get(OrderConfirmation, cid).status


def _place(client, headers, cid):
    return client.post("/api/orders", json={"confirmation_id": cid}, headers=headers)


def _order_count(factory, user_id: str) -> int:
    with session_scope(factory) as s:
        return len(s.scalars(select(Order).where(Order.user_id == user_id)).all())


def test_add_preview_clear_empties_backend_cart_and_kills_the_preview(env):
    client, factory = env
    headers, user_id = _user(client)
    d1, d2 = _two_dishes_same_restaurant(factory)
    _add(client, headers, d1)
    _add(client, headers, d2)
    cid = _preview(client, headers)

    cleared = client.delete("/api/cart", headers=headers)
    assert cleared.status_code == 200
    body = cleared.json()
    assert body["items"] == [] and body["item_count"] == 0 and body["subtotal"] == 0

    # The backend really is empty (what a browser refresh would load).
    fresh = client.get("/api/cart", headers=headers).json()
    assert fresh["items"] == [] and fresh["item_count"] == 0 and fresh["subtotal"] == 0

    assert _status(factory, cid) == "invalidated"
    res = _place(client, headers, cid)
    assert res.status_code == 409
    assert res.json()["detail"]["error_code"] == "CART_CHANGED"
    assert _order_count(factory, user_id) == 0


def test_old_confirmation_stays_dead_when_cart_returns_to_identical_state(env):
    """clear -> re-add exactly the same dishes: the cart hash matches, the ID must still fail."""
    client, factory = env
    headers, user_id = _user(client)
    d1, d2 = _two_dishes_same_restaurant(factory)
    _add(client, headers, d1)
    _add(client, headers, d2)
    old_cid = _preview(client, headers)

    client.delete("/api/cart", headers=headers)
    _add(client, headers, d1)
    _add(client, headers, d2)

    res = _place(client, headers, old_cid)
    assert res.status_code == 409
    assert res.json()["detail"]["error_code"] == "CART_CHANGED"
    assert _order_count(factory, user_id) == 0

    # A fresh preview of the current cart works normally.
    new_cid = _preview(client, headers)
    placed = _place(client, headers, new_cid)
    assert placed.status_code == 201, placed.text
    assert {i["dish_id"] for i in placed.json()["items"]} == {d1, d2}


@pytest.mark.parametrize("change", ["quantity", "remove_line", "add_more", "set_mode", "remove_mode"])
def test_every_successful_cart_change_invalidates_the_preview(env, change):
    client, factory = env
    headers, user_id = _user(client)
    d1, d2 = _two_dishes_same_restaurant(factory)
    cart = _add(client, headers, d1)
    _add(client, headers, d2)
    cid = _preview(client, headers)
    item_id = next(i["item_id"] for i in cart["items"] if i["dish_id"] == d1)

    if change == "quantity":
        res = client.patch(f"/api/cart/items/{item_id}", json={"quantity": 2}, headers=headers)
    elif change == "remove_line":
        res = client.delete(f"/api/cart/items/{item_id}", headers=headers)
    elif change == "add_more":
        res = client.post("/api/cart/items", json={"dish_id": d1, "quantity": 1}, headers=headers)
    elif change == "set_mode":
        res = client.post(
            "/api/cart/items", json={"dish_id": d1, "quantity": 3, "mode": "set"}, headers=headers
        )
    else:
        res = client.post(
            "/api/cart/items", json={"dish_id": d2, "quantity": 1, "mode": "remove"}, headers=headers
        )
    assert res.status_code == 200, res.text

    assert _status(factory, cid) == "invalidated"
    placed = _place(client, headers, cid)
    assert placed.status_code == 409
    assert placed.json()["detail"]["error_code"] == "CART_CHANGED"
    assert _order_count(factory, user_id) == 0


def test_two_consecutive_previews_only_the_latest_is_actionable(env):
    client, factory = env
    headers, user_id = _user(client)
    d1, _ = _two_dishes_same_restaurant(factory)
    _add(client, headers, d1)
    first = _preview(client, headers)
    second = _preview(client, headers)

    assert _status(factory, first) == "invalidated"
    assert _status(factory, second) == "pending"
    stale = _place(client, headers, first)
    assert stale.status_code == 409
    assert stale.json()["detail"]["error_code"] == "CONFIRMATION_INVALID"
    assert _place(client, headers, second).status_code == 201
    assert _order_count(factory, user_id) == 1


def test_blocked_cart_change_leaves_the_preview_valid(env):
    """A guardrail refusal changes nothing, so it must not invalidate anything either."""
    client, factory = env
    headers, user_id = _user(client, diet="veg")
    with session_scope(factory) as s:
        veg = s.scalars(select(Dish.id).where(Dish.veg_type == "veg").order_by(Dish.id)).first()
        nonveg = s.scalars(
            select(Dish.id).where(Dish.veg_type == "nonveg").order_by(Dish.id)
        ).first()
    _add(client, headers, veg)
    cid = _preview(client, headers)

    blocked = client.post("/api/cart/items", json={"dish_id": nonveg, "quantity": 1}, headers=headers)
    assert blocked.status_code == 403
    assert _status(factory, cid) == "pending"
    assert _place(client, headers, cid).status_code == 201
    assert _order_count(factory, user_id) == 1


def test_agent_drops_a_pending_preview_the_database_no_longer_honours(env):
    client, factory = env
    headers, user_id = _user(client)
    d1, _ = _two_dishes_same_restaurant(factory)
    _add(client, headers, d1)
    cid = _preview(client, headers)
    pending = PendingPreviewState(
        confirmation_id=cid,
        total=1,
        requires_high_value_confirm=False,
        over_budget=False,
        budget_acknowledgement_required=False,
    )

    with session_scope(factory) as s:
        user = s.get(User, user_id)
        assert _pending_preview_still_valid(s, user, pending) is pending
        assert _pending_preview_still_valid(s, user, None) is None

    client.delete("/api/cart", headers=headers)  # cart changed outside the conversation
    with session_scope(factory) as s:
        assert _pending_preview_still_valid(s, s.get(User, user_id), pending) is None

    # Another user's confirmation ID is never "pending" for this user.
    other_headers, other_id = _user(client)
    _add(client, other_headers, d1)
    other_cid = _preview(client, other_headers)
    with session_scope(factory) as s:
        foreign = PendingPreviewState(
            confirmation_id=other_cid,
            total=1,
            requires_high_value_confirm=False,
            over_budget=False,
            budget_acknowledgement_required=False,
        )
        assert _pending_preview_still_valid(s, s.get(User, user_id), foreign) is None
        assert _pending_preview_still_valid(s, s.get(User, other_id), foreign) is foreign
