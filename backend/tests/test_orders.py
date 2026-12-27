"""Automated tests for T07: Order Preview, Confirmation IDs, Placement, Tracking & Cancellation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.config import Settings
from backend.app.db import (
    build_engine,
    create_session_factory,
    get_db,
    init_db,
    session_scope,
    utcnow,
)
from backend.app.main import create_app
from backend.app.models import (
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    Restaurant,
    User,
)
from backend.app.seed import seed_database
from backend.app.services.orders import (
    OrderServiceError,
    cancel_order,
    issue_cancellation_consent,
    get_order,
    place_order,
    preview_order,
)

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture()
def order_env(tmp_path: Path):
    """Fresh isolated SQLite DB per test (safe for mutating dish price / restaurant status)."""
    db_file = tmp_path / "orders_test.db"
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


def _create_user(
    client: TestClient,
    *,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = None,
) -> tuple[dict[str, str], str]:
    profile: dict = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        profile["budget"] = budget
    res = client.post("/api/eval/token", json={"profile": profile})
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['token']}"}, body["user"]["id"]


def _find_dish(
    factory,
    *,
    min_price: int = 1,
    has_allergen: str | None = None,
    veg_type: str | None = None,
) -> tuple[str, str, int, str]:
    with session_scope(factory) as session:
        stmt = (
            select(Dish, Restaurant)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(True), Dish.price >= min_price)
        )
        if veg_type:
            stmt = stmt.where(Dish.veg_type == veg_type)
        for dish, rest in session.execute(stmt).all():
            codes = {
                row.allergen_code
                for row in session.scalars(
                    select(DishAllergen).where(DishAllergen.dish_id == dish.id)
                ).all()
            }
            if has_allergen and has_allergen not in codes:
                continue
            return dish.id, rest.id, dish.price, dish.name
    raise AssertionError("No seeded dish matched criteria.")


def _add_to_cart(client: TestClient, headers: dict[str, str], dish_id: str, qty: int = 1) -> dict:
    res = client.post(
        "/api/cart/items", json={"dish_id": dish_id, "quantity": qty}, headers=headers
    )
    assert res.status_code == 200, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Preview Tests
# ---------------------------------------------------------------------------


def test_preview_valid_cart_empty_cart_and_invalidation(order_env):
    client, _ = order_env
    headers, _ = _create_user(client, budget=2000)

    # Empty cart rejected
    empty_prev = client.post("/api/orders/preview", json={}, headers=headers)
    assert empty_prev.status_code == 400
    assert empty_prev.json()["detail"]["error_code"] == "CART_EMPTY"

    # Client-supplied totals/prices rejected
    _add_to_cart(client, headers, "D0001", 2)
    tamper = client.post("/api/orders/preview", json={"total": 1}, headers=headers)
    assert tamper.status_code == 422

    # Valid preview returns authoritative pricing, ETA, and 5-min confirmation ID
    p1 = client.post("/api/orders/preview", json={}, headers=headers)
    assert p1.status_code == 200, p1.text
    b1 = p1.json()
    assert b1["confirmation_id"].startswith("cnf_")
    assert b1["expires_at"] is not None
    assert b1["subtotal"] == b1["items"][0]["unit_price"] * 2
    assert b1["delivery_fee"] == 0
    assert b1["tax"] == 0
    assert b1["total"] == b1["subtotal"]
    assert b1["over_budget"] is False
    assert b1["requires_high_value_confirm"] is False

    # Newer preview invalidates previous confirmation ID
    p2 = client.post("/api/orders/preview", json={}, headers=headers).json()
    assert p2["confirmation_id"] != b1["confirmation_id"]
    stale = client.post(
        "/api/orders", json={"confirmation_id": b1["confirmation_id"]}, headers=headers
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["error_code"] == "CONFIRMATION_INVALID"


def test_preview_budget_acknowledgement_and_high_value_independence(order_env):
    client, factory = order_env
    dish_id, _, price, _ = _find_dish(factory, min_price=300)
    # Budget 400; ordering 10 x dish (>= 3000) triggers BOTH budget ack & high-value > 2000.
    qty = max(1, (2200 // price) + 1)
    headers, _ = _create_user(client, budget=400)
    _add_to_cart(client, headers, dish_id, qty)

    # Without acknowledgement: warning returned, NO confirmation ID issued.
    no_ack = client.post("/api/orders/preview", json={}, headers=headers)
    assert no_ack.status_code == 200
    nb = no_ack.json()
    assert nb["over_budget"] is True
    assert nb["budget_acknowledgement_required"] is True
    assert nb["budget_acknowledged"] is False
    assert nb["requires_high_value_confirm"] is True
    assert nb["confirmation_id"] is None
    assert len(nb["warnings"]) >= 2

    # With acknowledgement: confirmation ID issued, high-value flag still independently True.
    acked = client.post(
        "/api/orders/preview",
        json={"acknowledge_budget_overage": True},
        headers=headers,
    )
    assert acked.status_code == 200
    ab = acked.json()
    assert ab["over_budget"] is True
    assert ab["budget_acknowledgement_required"] is False
    assert ab["budget_acknowledged"] is True
    assert ab["requires_high_value_confirm"] is True
    assert ab["confirmation_id"].startswith("cnf_")

    # Placement without confirm_high_value must fail cleanly.
    blocked = client.post(
        "/api/orders",
        json={"confirmation_id": ab["confirmation_id"], "confirm_high_value": False},
        headers=headers,
    )
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["error_code"] == "HIGH_VALUE_CONFIRM_REQUIRED"

    # Placement WITH confirm_high_value=true succeeds!
    placed = client.post(
        "/api/orders",
        json={"confirmation_id": ab["confirmation_id"], "confirm_high_value": True},
        headers=headers,
    )
    assert placed.status_code == 201, placed.text
    assert placed.json()["status"] == "PLACED"
    assert placed.json()["total"] == ab["total"]


# ---------------------------------------------------------------------------
# Placement Security & Integrity Tests
# ---------------------------------------------------------------------------


def test_place_order_success_snapshot_cart_cleared_and_reuse_blocked(order_env):
    client, factory = order_env
    headers, _ = _create_user(client)
    cart = _add_to_cart(client, headers, "D0001", 2)
    unit_price = cart["items"][0]["unit_price"]
    dish_name = cart["items"][0]["name"]

    preview = client.post("/api/orders/preview", json={}, headers=headers).json()
    cid = preview["confirmation_id"]

    placed = client.post("/api/orders", json={"confirmation_id": cid}, headers=headers)
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert order["status"] == "PLACED"
    assert order["items"][0]["dish_id"] == "D0001"
    assert order["items"][0]["dish_name"] == dish_name
    assert order["items"][0]["unit_price"] == unit_price
    assert order["items"][0]["item_subtotal"] == unit_price * 2
    assert order["total"] == unit_price * 2

    # Cart cleared after success
    after_cart = client.get("/api/cart", headers=headers).json()
    assert after_cart["items"] == []
    assert after_cart["restaurant"] is None

    # Mutating catalog dish price later must NOT change historical order snapshot.
    with session_scope(factory) as session:
        dish = session.get(Dish, "D0001")
        dish.price = unit_price + 999
        dish.name = "Renamed Dish"
    tracked = client.get(f"/api/orders/{order['order_id']}", headers=headers).json()
    assert tracked["items"][0]["unit_price"] == unit_price
    assert tracked["items"][0]["dish_name"] == dish_name

    # Reusing consumed confirmation ID is rejected.
    reuse = client.post("/api/orders", json={"confirmation_id": cid}, headers=headers)
    assert reuse.status_code == 409
    assert reuse.json()["detail"]["error_code"] == "CONFIRMATION_ALREADY_USED"


def test_place_order_rejects_missing_invalid_expired_and_foreign_confirmation(order_env):
    client, factory = order_env
    alice_h, _ = _create_user(client)
    bob_h, _ = _create_user(client)

    _add_to_cart(client, alice_h, "D0001", 1)
    _add_to_cart(client, bob_h, "D0001", 1)
    alice_cid = client.post("/api/orders/preview", json={}, headers=alice_h).json()["confirmation_id"]

    # Missing confirmation_id
    assert client.post("/api/orders", json={}, headers=alice_h).status_code == 422

    # Unknown confirmation_id
    bad = client.post("/api/orders", json={"confirmation_id": "cnf_nonexistent"}, headers=alice_h)
    assert bad.status_code == 400
    assert bad.json()["detail"]["error_code"] == "CONFIRMATION_INVALID"

    # Bob cannot use Alice's confirmation ID
    foreign = client.post("/api/orders", json={"confirmation_id": alice_cid}, headers=bob_h)
    assert foreign.status_code == 400
    assert foreign.json()["detail"]["error_code"] == "CONFIRMATION_INVALID"

    # Expired confirmation rejected
    with session_scope(factory) as session:
        conf = session.get(OrderConfirmation, alice_cid)
        conf.expires_at = utcnow() - timedelta(seconds=5)
    expired = client.post("/api/orders", json={"confirmation_id": alice_cid}, headers=alice_h)
    assert expired.status_code == 400
    assert expired.json()["detail"]["error_code"] == "CONFIRMATION_EXPIRED"


def test_place_order_detects_cart_price_allergen_and_closed_changes(order_env):
    client, factory = order_env
    dish_id, rest_id, orig_price, _ = _find_dish(factory, has_allergen="peanut")
    headers, _ = _create_user(client, diet="nonveg", allergens=[])
    cart = _add_to_cart(client, headers, dish_id, 1)
    item_id = cart["items"][0]["item_id"]

    # 1. Cart quantity changed after preview
    cid1 = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    client.patch(f"/api/cart/items/{item_id}", json={"quantity": 2}, headers=headers)
    r1 = client.post("/api/orders", json={"confirmation_id": cid1}, headers=headers)
    assert r1.status_code == 409
    assert r1.json()["detail"]["error_code"] == "CART_CHANGED"

    # 2. Price modified in DB after preview
    cid2 = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    with session_scope(factory) as session:
        d = session.get(Dish, dish_id)
        d.price = orig_price + 50
    r2 = client.post("/api/orders", json={"confirmation_id": cid2}, headers=headers)
    assert r2.status_code == 409
    assert r2.json()["detail"]["error_code"] == "CART_CHANGED"

    # 3. Allergen profile changed after preview
    cid3 = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    client.patch("/api/profile", json={"allergens": ["peanut"]}, headers=headers)
    r3 = client.post("/api/orders", json={"confirmation_id": cid3}, headers=headers)
    assert r3.status_code == 403
    assert r3.json()["detail"]["error_code"] == "ALLERGEN_CONFLICT"

    # 4. Restaurant closed after preview (clear allergy first so closed check fires)
    client.patch("/api/profile", json={"allergens": []}, headers=headers)
    cid4 = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    with session_scope(factory) as session:
        r = session.get(Restaurant, rest_id)
        r.is_open = False
    r4 = client.post("/api/orders", json={"confirmation_id": cid4}, headers=headers)
    assert r4.status_code == 409
    assert r4.json()["detail"]["error_code"] == "RESTAURANT_CLOSED"


def test_place_order_rollback_leaves_confirmation_pending_and_cart_intact(order_env):
    client, factory = order_env
    headers, user_id = _create_user(client)
    _add_to_cart(client, headers, "D0001", 1)
    cid = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    settings = Settings(_env_file=None)

    with patch("backend.app.services.orders.OrderItem", side_effect=RuntimeError("db write fail")):
        with pytest.raises(RuntimeError, match="db write fail"):
            with session_scope(factory) as session:
                user = session.get(User, user_id)
                place_order(
                    session,
                    user,
                    confirmation_id=cid,
                    confirm_high_value=False,
                    idempotency_key=None,
                    settings=settings,
                )

    with session_scope(factory) as session:
        conf = session.get(OrderConfirmation, cid)
        assert conf.status == "pending"
        assert session.scalars(select(Order)).all() == []
    assert len(client.get("/api/cart", headers=headers).json()["items"]) == 1


def test_concurrent_confirmation_consumption_allows_exactly_one(order_env):
    client, factory = order_env
    headers, user_id = _create_user(client)
    _add_to_cart(client, headers, "D0001", 1)
    cid = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    settings = Settings(_env_file=None)

    def attempt_place() -> str:
        session = factory()
        try:
            user = session.get(User, user_id)
            order = place_order(
                session,
                user,
                confirmation_id=cid,
                confirm_high_value=False,
                idempotency_key=None,
                settings=settings,
            )
            return f"OK:{order.order_id}"
        except OrderServiceError as exc:
            return f"ERR:{exc.error_code}"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt_place(), range(2)))

    successes = [o for o in outcomes if o.startswith("OK:")]
    failures = [o for o in outcomes if o.startswith("ERR:")]
    assert len(successes) == 1, outcomes
    assert len(failures) == 1, outcomes


# ---------------------------------------------------------------------------
# Tracking & Cancellation Tests
# ---------------------------------------------------------------------------


def test_order_listing_detail_isolation_and_lifecycle_transitions(order_env):
    client, factory = order_env
    alice_h, alice_id = _create_user(client)
    bob_h, _ = _create_user(client)
    settings = Settings(
        _env_file=None,
        accept_delay_sec=20,
        prep_start_sec=45,
        dispatch_sec=180,
        deliver_sec=360,
    )

    _add_to_cart(client, alice_h, "D0001", 1)
    t0 = utcnow()
    with session_scope(factory) as session:
        alice = session.get(User, alice_id)
        prev = preview_order(
            session,
            alice,
            delivery_address="12 MG Road",
            acknowledge_budget_overage=True,
            settings=settings,
            now=t0,
        )
        placed = place_order(
            session,
            alice,
            confirmation_id=prev.confirmation_id,
            confirm_high_value=False,
            idempotency_key=None,
            settings=settings,
            now=t0,
        )
    oid = placed.order_id
    assert placed.status == "PLACED"

    # Ownership isolation & no-store cache header
    assert client.get("/api/orders", headers=alice_h).json()["total"] == 1
    assert client.get("/api/orders", headers=bob_h).json()["total"] == 0
    alice_detail = client.get(f"/api/orders/{oid}", headers=alice_h)
    assert alice_detail.status_code == 200
    assert alice_detail.headers.get("cache-control") == "no-store"
    assert client.get(f"/api/orders/{oid}", headers=bob_h).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", json={}, headers=bob_h).status_code == 404

    # Forward monotonic progression
    with session_scope(factory) as session:
        alice = session.get(User, alice_id)
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=25)).status == "ACCEPTED"
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=60)).status == "PREPARING"
        # Earlier timestamp must NOT move status backwards.
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=5)).status == "PREPARING"
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=200)).status == "OUT_FOR_DELIVERY"
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=400)).status == "DELIVERED"
        # Delivered stays delivered.
        assert get_order(session, alice, oid, settings=settings, now=t0 + timedelta(seconds=10)).status == "DELIVERED"


@pytest.mark.parametrize(
    "elapsed_sec, expected_status, can_cancel",
    [
        (0, "PLACED", True),
        (25, "ACCEPTED", True),
        (60, "PREPARING", True),
        (200, "OUT_FOR_DELIVERY", False),
        (400, "DELIVERED", False),
    ],
)
def test_cancellation_allowed_and_disallowed_states(
    order_env, elapsed_sec, expected_status, can_cancel
):
    client, factory = order_env
    headers, user_id = _create_user(client)
    settings = Settings(
        _env_file=None,
        accept_delay_sec=20,
        prep_start_sec=45,
        dispatch_sec=180,
        deliver_sec=360,
    )
    _add_to_cart(client, headers, "D0001", 1)
    t0 = utcnow()

    with session_scope(factory) as session:
        user = session.get(User, user_id)
        prev = preview_order(
            session,
            user,
            delivery_address="12 MG Road",
            acknowledge_budget_overage=True,
            settings=settings,
            now=t0,
        )
        placed = place_order(
            session,
            user,
            confirmation_id=prev.confirmation_id,
            confirm_high_value=False,
            idempotency_key=None,
            settings=settings,
            now=t0,
        )
        oid = placed.id if hasattr(placed, "id") else placed.order_id
        check_now = t0 + timedelta(seconds=elapsed_sec)
        current = get_order(session, user, oid, settings=settings, now=check_now)
        assert current.status == expected_status

        if can_cancel:
            consent = issue_cancellation_consent(session, user, oid, settings=settings, now=check_now)
            cancelled = cancel_order(
                session,
                user,
                oid,
                cancellation_token=consent.cancellation_token,
                reason="Changed mind",
                settings=settings,
                now=check_now,
            )
            assert cancelled.status == "CANCELLED"
            assert cancelled.cancelled_at is not None
            assert cancelled.cancel_reason == "Changed mind"
            # Cancelled orders must NEVER advance even after deliver_sec has elapsed.
            after_deliver = get_order(
                session,
                user,
                oid,
                settings=settings,
                now=t0 + timedelta(seconds=settings.deliver_sec + 120),
            )
            assert after_deliver.status == "CANCELLED"
            assert after_deliver.delivered_at is None
            # Cancelling again from CANCELLED must fail and include latest snapshot.
            with pytest.raises(OrderServiceError) as exc_again:
                cancel_order(
                    session,
                    user,
                    oid,
                    cancellation_token=consent.cancellation_token,
                    reason="Second try",
                    settings=settings,
                    now=check_now,
                )
            assert exc_again.value.error_code == "NOT_CANCELLABLE"
            assert exc_again.value.details["order"]["status"] == "CANCELLED"
        else:
            with pytest.raises(OrderServiceError) as exc:
                cancel_order(
                    session,
                    user,
                    oid,
                    cancellation_token=None,
                    reason="Too late",
                    settings=settings,
                    now=check_now,
                )
            assert exc.value.error_code == "NOT_CANCELLABLE"
            latest_order = exc.value.details["order"]
            assert latest_order["order_id"] == oid
            assert latest_order["status"] == expected_status
            assert any(
                evt["stage"] == expected_status and evt["completed"] is True
                for evt in latest_order["timeline"]
            )


# ---------------------------------------------------------------------------
# Server-enforced, two-step cancellation consent (REST and service level).
# ---------------------------------------------------------------------------


def _place_via_rest(client: TestClient, headers: dict[str, str], dish_id: str = "D0001") -> str:
    _add_to_cart(client, headers, dish_id, 1)
    prev = client.post("/api/orders/preview", json={"acknowledge_budget_overage": True}, headers=headers)
    assert prev.status_code == 200, prev.text
    placed = client.post(
        "/api/orders", json={"confirmation_id": prev.json()["confirmation_id"]}, headers=headers
    )
    assert placed.status_code == 201, placed.text
    return placed.json()["order_id"]


def _status(client: TestClient, headers: dict[str, str], oid: str) -> str:
    return client.get(f"/api/orders/{oid}", headers=headers).json()["status"]


def _consent(client: TestClient, headers: dict[str, str], oid: str):
    return client.post(f"/api/orders/{oid}/cancel-consent", headers=headers)


def test_rest_cancel_without_token_is_rejected_and_cancels_nothing(order_env):
    client, factory = order_env
    h, _ = _create_user(client)
    oid = _place_via_rest(client, h)
    for body in ({}, {"reason": "changed my mind"}, {"cancellation_token": ""}, {"cancellation_token": "   "}):
        res = client.post(f"/api/orders/{oid}/cancel", json=body, headers=h)
        assert res.status_code == 428, (body, res.text)
        detail = res.json()["detail"]
        assert detail["error_code"] == "CANCELLATION_CONFIRMATION_REQUIRED"
        assert detail["details"]["cancelled"] is False
    # A missing body is rejected the same way.
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 428
    assert _status(client, h, oid) == "PLACED"
    # Forged token
    forged = client.post(f"/api/orders/{oid}/cancel", json={"cancellation_token": "cxl_forged"}, headers=h)
    assert forged.status_code == 403
    assert forged.json()["detail"]["error_code"] == "CANCELLATION_TOKEN_INVALID"
    assert _status(client, h, oid) == "PLACED"


def test_valid_token_cancels_the_intended_order_exactly_once(order_env):
    client, factory = order_env
    h, user_id = _create_user(client)
    oid = _place_via_rest(client, h)

    issued = _consent(client, h, oid)
    assert issued.status_code == 201, issued.text
    body = issued.json()
    token = body["cancellation_token"]
    assert token.startswith("cxl_") and body["order_id"] == oid and body["order_status"] == "PLACED"
    assert 0 < body["expires_in_seconds"] <= 300
    # Issuing a token cancels nothing.
    assert _status(client, h, oid) == "PLACED"

    ok = client.post(f"/api/orders/{oid}/cancel", json={"cancellation_token": token, "reason": "x"}, headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "CANCELLED"

    # Reuse is rejected (the order is now terminal, so it is reported as NOT_CANCELLABLE).
    again = client.post(f"/api/orders/{oid}/cancel", json={"cancellation_token": token}, headers=h)
    assert again.status_code == 409
    assert again.json()["detail"]["error_code"] == "NOT_CANCELLABLE"
    # No token is issued for an order that can no longer be cancelled.
    assert _consent(client, h, oid).status_code == 409

    with session_scope(factory) as session:
        from backend.app.models import OrderCancellationConsent

        row = session.get(OrderCancellationConsent, token)
        assert row.status == "consumed" and row.user_id == user_id and row.order_id == oid


def test_token_is_bound_to_user_and_exact_order(order_env):
    client, _ = order_env
    alice_h, _ = _create_user(client)
    bob_h, _ = _create_user(client)
    a1 = _place_via_rest(client, alice_h, "D0001")
    a2 = _place_via_rest(client, alice_h, "D0001")
    b1 = _place_via_rest(client, bob_h, "D0001")

    a1_token = _consent(client, alice_h, a1).json()["cancellation_token"]

    # Wrong order (same user): token for a1 cannot cancel a2.
    wrong = client.post(f"/api/orders/{a2}/cancel", json={"cancellation_token": a1_token}, headers=alice_h)
    assert wrong.status_code == 403
    assert wrong.json()["detail"]["error_code"] == "CANCELLATION_TOKEN_WRONG_ORDER"

    # Cross-user: Bob cannot use Alice's token on Alice's order (not his order -> 404) ...
    assert client.post(f"/api/orders/{a1}/cancel", json={"cancellation_token": a1_token}, headers=bob_h).status_code == 404
    # ... nor on his own order, and cannot request a token for Alice's order.
    cross = client.post(f"/api/orders/{b1}/cancel", json={"cancellation_token": a1_token}, headers=bob_h)
    assert cross.status_code == 403
    assert cross.json()["detail"]["error_code"] == "CANCELLATION_TOKEN_INVALID"
    assert _consent(client, bob_h, a1).status_code == 404

    for oid, h in ((a1, alice_h), (a2, alice_h), (b1, bob_h)):
        assert _status(client, h, oid) == "PLACED"

    # The rejected attempts did not spend the token: the intended order still cancels.
    ok = client.post(f"/api/orders/{a1}/cancel", json={"cancellation_token": a1_token}, headers=alice_h)
    assert ok.status_code == 200 and ok.json()["status"] == "CANCELLED"
    assert _status(client, alice_h, a2) == "PLACED"


def test_expired_and_superseded_tokens_are_rejected(order_env):
    client, factory = order_env
    h, user_id = _create_user(client)
    settings = Settings(_env_file=None, cancellation_consent_ttl_seconds=60)
    oid = _place_via_rest(client, h)
    t0 = utcnow()
    with session_scope(factory) as session:
        user = session.get(User, user_id)
        old = issue_cancellation_consent(session, user, oid, settings=settings, now=t0)
        assert old.expires_in_seconds == 60
        with pytest.raises(OrderServiceError) as exc:
            cancel_order(
                session, user, oid, cancellation_token=old.cancellation_token, reason=None,
                settings=settings, now=t0 + timedelta(seconds=61),
            )
        assert exc.value.error_code == "CANCELLATION_TOKEN_EXPIRED"

        first = issue_cancellation_consent(session, user, oid, settings=settings, now=t0 + timedelta(seconds=62))
        second = issue_cancellation_consent(session, user, oid, settings=settings, now=t0 + timedelta(seconds=63))
        with pytest.raises(OrderServiceError) as exc:
            cancel_order(
                session, user, oid, cancellation_token=first.cancellation_token, reason=None,
                settings=settings, now=t0 + timedelta(seconds=64),
            )
        assert exc.value.error_code == "CANCELLATION_TOKEN_INVALID"  # superseded by `second`
        assert get_order(session, user, oid, settings=settings, now=t0 + timedelta(seconds=64)).status != "CANCELLED"
        done = cancel_order(
            session, user, oid, cancellation_token=second.cancellation_token, reason=None,
            settings=settings, now=t0 + timedelta(seconds=65),
        )
        assert done.status == "CANCELLED"


def test_default_consent_ttl_is_two_minutes_and_enforced_at_the_boundary(order_env):
    client, factory = order_env
    h, user_id = _create_user(client)
    settings = Settings(_env_file=None)
    assert settings.cancellation_consent_ttl_seconds == 120
    oid = _place_via_rest(client, h)
    t0 = utcnow()
    with session_scope(factory) as session:
        user = session.get(User, user_id)
        late = issue_cancellation_consent(session, user, oid, settings=settings, now=t0)
        assert late.expires_in_seconds == 120
        with pytest.raises(OrderServiceError) as exc:
            cancel_order(
                session, user, oid, cancellation_token=late.cancellation_token, reason=None,
                settings=settings, now=t0 + timedelta(seconds=120),
            )
        assert exc.value.error_code == "CANCELLATION_TOKEN_EXPIRED"
        assert exc.value.http_status == 410
        # An expired token stays dead even if a clock-skewed caller retries "earlier".
        with pytest.raises(OrderServiceError) as exc:
            cancel_order(
                session, user, oid, cancellation_token=late.cancellation_token, reason=None,
                settings=settings, now=t0 + timedelta(seconds=10),
            )
        assert exc.value.error_code == "CANCELLATION_TOKEN_EXPIRED"
        assert get_order(session, user, oid, settings=settings, now=t0).status != "CANCELLED"

        t1 = t0 + timedelta(seconds=1)
        fresh = issue_cancellation_consent(session, user, oid, settings=settings, now=t1)
        done = cancel_order(
            session, user, oid, cancellation_token=fresh.cancellation_token, reason=None,
            settings=settings, now=t1 + timedelta(seconds=119),
        )
        assert done.status == "CANCELLED"


def test_concurrent_cancellations_with_one_token_cancel_exactly_once(order_env):
    client, factory = order_env
    h, user_id = _create_user(client)
    oid = _place_via_rest(client, h)
    token = _consent(client, h, oid).json()["cancellation_token"]
    settings = Settings(_env_file=None)

    def attempt_cancel() -> str:
        session = factory()
        try:
            user = session.get(User, user_id)
            result = cancel_order(
                session, user, oid, cancellation_token=token, reason=None, settings=settings
            )
            return f"OK:{result.status}"
        except OrderServiceError as exc:
            return f"ERR:{exc.error_code}"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: attempt_cancel(), range(4)))

    assert outcomes.count("OK:CANCELLED") == 1, outcomes
    assert all(
        o in ("OK:CANCELLED", "ERR:CANCELLATION_TOKEN_ALREADY_USED", "ERR:NOT_CANCELLABLE") for o in outcomes
    ), outcomes
    with session_scope(factory) as session:
        from backend.app.models import AuditLog, OrderCancellationConsent

        assert session.get(OrderCancellationConsent, token).status == "consumed"
        allowed = session.scalars(
            select(AuditLog).where(AuditLog.action == "order.cancel", AuditLog.outcome == "allow")
        ).all()
        assert len(allowed) == 1


def test_consent_tokens_are_not_issued_for_terminal_orders(order_env):
    client, factory = order_env
    h, user_id = _create_user(client)
    oid = _place_via_rest(client, h)
    settings = Settings(_env_file=None, accept_delay_sec=1, prep_start_sec=2, dispatch_sec=3, deliver_sec=4)
    with session_scope(factory) as session:
        user = session.get(User, user_id)
        with pytest.raises(OrderServiceError) as exc:
            issue_cancellation_consent(
                session, user, oid, settings=settings, now=utcnow() + timedelta(minutes=10)
            )
        assert exc.value.error_code == "NOT_CANCELLABLE"
        assert exc.value.details["status"] == "DELIVERED"
        from backend.app.models import OrderCancellationConsent

        assert session.scalars(
            select(OrderCancellationConsent).where(OrderCancellationConsent.order_id == oid)
        ).all() == []
