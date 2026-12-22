"""Automated tests for T02: Configuration & SQLAlchemy Database Layer."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, select, text, update
from sqlalchemy.exc import IntegrityError

from backend.app.config import Settings
from backend.app.db import (
    Base,
    build_engine,
    create_session_factory,
    init_db,
    session_scope,
    utcnow,
)
from backend.app.models import (
    Allergen,
    AuthToken,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
    UserAllergen,
)


@pytest.fixture()
def temp_db(tmp_path: Path):
    """Provide an isolated temporary SQLite file DB, initialized cleanly."""
    db_file = tmp_path / "twiggy_test.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    try:
        yield engine, factory
    finally:
        engine.dispose()


def _make_restaurant(restaurant_id: str = "R001", **overrides) -> Restaurant:
    defaults = dict(
        id=restaurant_id,
        name="Chaat Hub 1",
        city="Bengaluru",
        cuisine="South Indian",
        description="South Indian favourites in Bengaluru, cooked fresh.",
        lat=13.04221,
        lng=77.61355,
        rating=4.7,
        open_hours="10:00-23:00",
        open_time="10:00",
        close_time="23:00",
        is_overnight=False,
        is_open=True,
        price_band=2,
        suspicious_content_flag=False,
    )
    defaults.update(overrides)
    return Restaurant(**defaults)


def _make_dish(
    dish_id: str = "D0001",
    restaurant_id: str = "R001",
    **overrides,
) -> Dish:
    defaults = dict(
        id=dish_id,
        restaurant_id=restaurant_id,
        name="Mysore Masala Dosa",
        veg_type="veg",
        jain_friendly=False,
        spice_level=4,
        price=343,
        prep_minutes=10,
        rating=4.1,
    )
    defaults.update(overrides)
    return Dish(**defaults)


def _make_user(email: str = "alice@example.com", **overrides) -> User:
    defaults = dict(
        email=email,
        name="Alice",
        password_hash="$argon2id$placeholder_hash",
        city="Bengaluru",
        diet="veg",
        default_address="12 MG Road, Bengaluru",
        delivery_lat=12.9716,
        delivery_lng=77.5946,
        max_budget=500,
    )
    defaults.update(overrides)
    return User(**defaults)


def test_settings_defaults_and_url_normalization():
    settings = Settings(_env_file=None)
    assert settings.is_sqlite is True
    assert settings.enforce_open_hours is False
    assert settings.strict_budget_enforcement is False
    assert settings.high_value_threshold_inr == 2000
    assert settings.flat_delivery_fee_inr == 0
    assert settings.tax_rate == 0.0
    assert settings.llm_provider == "none"
    assert settings.gemini_api_key is None
    assert settings.clock_tz == "Asia/Kolkata"

    pg_legacy = Settings(_env_file=None, database_url="postgres://user:pass@host:5432/db")
    assert pg_legacy.database_url == "postgresql+psycopg://user:pass@host:5432/db"
    assert pg_legacy.is_sqlite is False

    pg_std = Settings(_env_file=None, database_url="postgresql://user:pass@host:5432/db")
    assert pg_std.database_url == "postgresql+psycopg://user:pass@host:5432/db"


def test_settings_validation_rejects_bad_values():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="   ")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, clock_tz="Invalid/Timezone")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, tax_rate=1.5)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, accept_delay_sec=100, prep_start_sec=50)


def test_database_connection_fk_pragma_and_schema_creation(temp_db):
    engine, _ = temp_db
    with engine.connect() as conn:
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        assert fk_enabled == 1

    table_names = set(inspect(engine).get_table_names())
    expected_tables = {
        "restaurants",
        "dishes",
        "allergens",
        "dish_allergens",
        "users",
        "user_allergens",
        "auth_tokens",
        "carts",
        "cart_items",
        "order_confirmations",
        "orders",
        "order_items",
        "conversations",
        "messages",
        "audit_logs",
    }
    assert expected_tables.issubset(table_names)
    assert set(Base.metadata.tables.keys()) == table_names

    # Calling init_db again must be non-destructive.
    init_db(engine)
    assert set(inspect(engine).get_table_names()) == table_names


def test_foreign_key_enforcement_rejects_orphan_dish(temp_db):
    _, factory = temp_db
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_dish(dish_id="D9999", restaurant_id="R999"))


def test_restaurant_dish_relationship_and_duplicate_names_allowed(temp_db):
    _, factory = temp_db
    with session_scope(factory) as session:
        session.add(_make_restaurant("R001"))
        session.add(
            _make_dish("D0003", "R001", name="Rava Upma", spice_level=0, price=343)
        )
        session.add(
            _make_dish("D0004", "R001", name="Rava Upma", spice_level=0, price=286)
        )

    with session_scope(factory) as session:
        rest = session.get(Restaurant, "R001")
        assert rest is not None
        assert len(rest.dishes) == 2
        assert {d.id for d in rest.dishes} == {"D0003", "D0004"}
        assert {d.spice_level for d in rest.dishes} == {0}
        assert {d.price for d in rest.dishes} == {286, 343}


def test_allergen_relationships_for_dishes_and_users(temp_db):
    _, factory = temp_db
    with session_scope(factory) as session:
        session.add(_make_restaurant("R001"))
        session.add(_make_dish("D0001", "R001", name="Peanut Chikki"))
        session.add(Allergen(code="peanut", display_name="Peanut"))
        session.add(Allergen(code="dairy", display_name="Dairy"))
        user = _make_user("bob@example.com")
        session.add(user)
        session.flush()
        session.add(DishAllergen(dish_id="D0001", allergen_code="peanut"))
        session.add(UserAllergen(user_id=user.id, allergen_code="peanut"))

    with session_scope(factory) as session:
        dish = session.get(Dish, "D0001")
        user = session.scalar(select(User).where(User.email == "bob@example.com"))
        assert dish is not None and user is not None
        assert [link.allergen.code for link in dish.allergen_links] == ["peanut"]
        assert [link.allergen.code for link in user.allergen_links] == ["peanut"]

    # Duplicate allergen link violates composite primary key.
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(DishAllergen(dish_id="D0001", allergen_code="peanut"))


def test_check_and_unique_constraints(temp_db):
    _, factory = temp_db

    # price_band 1, 2, and 3 are valid; 0 and 4 must fail.
    with session_scope(factory) as session:
        session.add(_make_restaurant("R001", price_band=1))
        session.add(_make_restaurant("R002", price_band=2))
        session.add(_make_restaurant("R003", price_band=3))
        session.add(_make_dish("D0001", "R001", spice_level=0))
        session.add(_make_dish("D0002", "R001", spice_level=5))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_dish("D0003", "R001", spice_level=6))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_dish("D0004", "R001", spice_level=-1))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_dish("D0005", "R001", price=0))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_dish("D0006", "R001", veg_type="vegan"))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_restaurant("R004", price_band=0))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_restaurant("R005", price_band=4))

    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(_make_user("u1@example.com", diet="keto"))


def test_user_cart_order_isolation_and_cascades(temp_db):
    _, factory = temp_db
    with session_scope(factory) as session:
        session.add(_make_restaurant("R001"))
        session.add(_make_dish("D0001", "R001", price=200))
        alice = _make_user("alice@example.com")
        bob = _make_user("bob@example.com")
        session.add_all([alice, bob])
        session.flush()

        session.add(AuthToken(user_id=alice.id, token_hash="a" * 64, label="web"))
        alice_cart = Cart(user_id=alice.id, restaurant_id="R001")
        bob_cart = Cart(user_id=bob.id, restaurant_id="R001")
        session.add_all([alice_cart, bob_cart])
        session.flush()
        session.add(CartItem(cart_id=alice_cart.id, dish_id="D0001", quantity=2))
        alice_id, bob_id = alice.id, bob.id

    # A user cannot own two carts (UNIQUE user_id).
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(Cart(user_id=alice_id, restaurant_id="R001"))

    # A cart cannot hold duplicate rows for the same dish_id.
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            cart = session.scalar(select(Cart).where(Cart.user_id == alice_id))
            session.add(CartItem(cart_id=cart.id, dish_id="D0001", quantity=1))

    # Alice and Bob carts remain strictly isolated.
    with session_scope(factory) as session:
        alice_c = session.scalar(select(Cart).where(Cart.user_id == alice_id))
        bob_c = session.scalar(select(Cart).where(Cart.user_id == bob_id))
        assert len(alice_c.items) == 1
        assert len(bob_c.items) == 0

    # Deleting Alice cascades her tokens, cart, and cart items without touching Bob.
    with session_scope(factory) as session:
        alice = session.get(User, alice_id)
        session.delete(alice)

    with session_scope(factory) as session:
        assert session.scalar(select(Cart).where(Cart.user_id == alice_id)) is None
        assert session.scalar(select(AuthToken).where(AuthToken.user_id == alice_id)) is None
        assert session.scalar(select(Cart).where(Cart.user_id == bob_id)) is not None


def test_atomic_order_confirmation_and_order_snapshot(temp_db):
    _, factory = temp_db
    now = utcnow()
    with session_scope(factory) as session:
        session.add(_make_restaurant("R001"))
        session.add(_make_dish("D0001", "R001", name="Masala Dosa", price=300))
        user = _make_user("carol@example.com")
        session.add(user)
        session.flush()
        user_id = user.id

        session.add(
            OrderConfirmation(
                confirmation_id="cnf_test_001",
                user_id=user_id,
                restaurant_id="R001",
                cart_snapshot_hash="h" * 64,
                subtotal=600,
                delivery_fee=0,
                tax=0,
                total=600,
                delivery_address="12 MG Road, Bengaluru",
                eta_minutes=22,
                requires_high_value_ack=False,
                status="pending",
                expires_at=now + timedelta(minutes=5),
            )
        )

    # First conditional UPDATE consumes the pending confirmation atomically.
    with session_scope(factory) as session:
        order = Order(
            id="ORD-TEST0001",
            user_id=user_id,
            restaurant_id="R001",
            status="PLACED",
            subtotal=600,
            delivery_fee=0,
            tax=0,
            total=600,
            distance_km=2.5,
            eta_minutes=22,
            delivery_address="12 MG Road, Bengaluru",
            delivery_lat=12.9716,
            delivery_lng=77.5946,
        )
        session.add(order)
        session.flush()
        session.add(
            OrderItem(
                order_id=order.id,
                dish_id="D0001",
                dish_name_snapshot="Masala Dosa",
                unit_price_snapshot=300,
                quantity=2,
                line_total=600,
            )
        )
        result = session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.confirmation_id == "cnf_test_001",
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.status == "pending",
            )
            .values(status="consumed", consumed_at=utcnow(), order_id=order.id)
        )
        assert result.rowcount == 1

    # Second attempt to consume the same confirmation affects 0 rows.
    with session_scope(factory) as session:
        replay = session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.confirmation_id == "cnf_test_001",
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.status == "pending",
            )
            .values(status="consumed", consumed_at=utcnow())
        )
        assert replay.rowcount == 0


def test_transaction_rollback_leaves_database_clean(temp_db):
    _, factory = temp_db
    with pytest.raises(RuntimeError, match="boom"):
        with session_scope(factory) as session:
            session.add(_make_restaurant("R001"))
            session.add(_make_dish("D0001", "R001"))
            session.flush()
            raise RuntimeError("boom")

    with session_scope(factory) as session:
        assert session.get(Restaurant, "R001") is None
        assert session.get(Dish, "D0001") is None
