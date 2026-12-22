"""Automated tests for T04: Authentication, User Profiles, and Eval Token Endpoint."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.db import (
    build_engine,
    create_session_factory,
    get_db,
    init_db,
    session_scope,
    utcnow,
)
from backend.app.main import create_app
from backend.app.models import Allergen, AuditLog, AuthToken, User
from backend.app.security import hash_token, verify_password
from backend.app.seed import CANONICAL_ALLERGENS


@pytest.fixture()
def api_env(tmp_path: Path):
    """Isolated temp SQLite database + FastAPI TestClient wired via get_db override."""
    db_file = tmp_path / "auth_test.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)

    with session_scope(factory) as session:
        for code, display_name in CANONICAL_ALLERGENS.items():
            session.add(Allergen(code=code, display_name=display_name))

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


def _register(client: TestClient, **overrides):
    payload = {
        "name": "Alice Sharma",
        "email": "alice@example.com",
        "password": "StrongPassword123!",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 500,
    }
    payload.update(overrides)
    return client.post("/api/auth/register", json=payload)


def test_successful_registration_hashes_password_and_token(api_env):
    client, factory = api_env
    res = _register(client, email="Alice@Example.com")
    assert res.status_code == 201, res.text
    body = res.json()

    assert body["token"].startswith("twg_")
    assert body["token_type"] == "bearer"
    assert body["label"] == "web"
    assert body["expires_at"] is not None
    user_data = body["user"]
    assert user_data["email"] == "alice@example.com"
    assert user_data["diet"] == "veg"
    assert user_data["allergens"] == ["peanut"]
    assert user_data["budget"] == 500
    assert "password_hash" not in user_data
    assert "password" not in user_data
    assert "token_hash" not in body

    raw_token = body["token"]
    with session_scope(factory) as session:
        db_user = session.scalar(select(User).where(User.email == "alice@example.com"))
        assert db_user is not None
        assert db_user.password_hash != "StrongPassword123!"
        assert db_user.password_hash.startswith("$argon2")
        assert verify_password("StrongPassword123!", db_user.password_hash) is True
        assert verify_password("WrongPassword!", db_user.password_hash) is False

        token_row = session.get(AuthToken, body["token_id"])
        assert token_row is not None
        assert token_row.token_hash != raw_token
        assert token_row.token_hash == hash_token(raw_token)

        # Audit logs must never contain raw token or plaintext password.
        audit_blobs = [
            f"{a.reason or ''} {a.metadata_json or ''}"
            for a in session.scalars(select(AuditLog)).all()
        ]
        assert all(raw_token not in blob for blob in audit_blobs)
        assert all("StrongPassword123!" not in blob for blob in audit_blobs)


def test_duplicate_email_registration_rejected_case_insensitively(api_env):
    client, _ = api_env
    first = _register(client, email="dup@example.com")
    assert first.status_code == 201
    second = _register(client, email="DUP@example.com")
    assert second.status_code == 409


def test_login_success_and_wrong_password_or_unknown_email(api_env):
    client, _ = api_env
    assert _register(client, email="bob@example.com").status_code == 201

    ok = client.post(
        "/api/auth/login",
        json={"email": "BOB@example.com", "password": "StrongPassword123!"},
    )
    assert ok.status_code == 200
    assert ok.json()["token"].startswith("twg_")

    wrong_pw = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401

    unknown_email = client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": "StrongPassword123!"},
    )
    assert unknown_email.status_code == 401
    assert wrong_pw.json()["detail"] == unknown_email.json()["detail"]


def test_bearer_token_auth_invalid_expired_and_revoked(api_env):
    client, factory = api_env
    reg = _register(client).json()
    raw_token = reg["token"]
    headers = {"Authorization": f"Bearer {raw_token}"}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"

    # Missing / malformed / unknown token rejected.
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401
    assert (
        client.get("/api/auth/me", headers={"Authorization": "Bearer twg_unknown"}).status_code
        == 401
    )

    # Logout revokes token immediately.
    logout = client.post("/api/auth/logout", headers=headers)
    assert logout.status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401

    # Expired token rejected.
    login_data = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword123!"},
    ).json()
    exp_token = login_data["token"]
    with session_scope(factory) as session:
        row = session.get(AuthToken, login_data["token_id"])
        row.expires_at = utcnow() - timedelta(seconds=10)
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {exp_token}"}).status_code
        == 401
    )


def test_mint_additional_labeled_token_independent_revocation(api_env):
    client, _ = api_env
    reg = _register(client).json()
    web_headers = {"Authorization": f"Bearer {reg['token']}"}

    minted = client.post("/api/auth/tokens", json={"label": "mcp"}, headers=web_headers)
    assert minted.status_code == 201
    mcp_headers = {"Authorization": f"Bearer {minted.json()['token']}"}
    assert minted.json()["label"] == "mcp"

    assert client.get("/api/profile", headers=mcp_headers).status_code == 200
    assert client.post("/api/auth/logout", headers=mcp_headers).status_code == 200
    assert client.get("/api/profile", headers=mcp_headers).status_code == 401
    assert client.get("/api/profile", headers=web_headers).status_code == 200


def test_profile_retrieval_update_and_user_isolation(api_env):
    client, _ = api_env
    alice = _register(client, email="alice@example.com", name="Alice").json()
    bob = _register(
        client,
        email="bob@example.com",
        name="Bob",
        city="Pune",
        diet="nonveg",
        allergens=["dairy"],
        budget=800,
    ).json()

    alice_headers = {"Authorization": f"Bearer {alice['token']}"}
    bob_headers = {"Authorization": f"Bearer {bob['token']}"}

    get_a = client.get("/api/profile", headers=alice_headers)
    assert get_a.status_code == 200
    assert get_a.json()["name"] == "Alice"
    assert "password_hash" not in get_a.json()

    # Client-supplied ownership fields must be rejected.
    spoof = client.patch(
        "/api/profile",
        json={"id": alice["user"]["id"], "name": "Hacked"},
        headers=bob_headers,
    )
    assert spoof.status_code == 422

    # Bob updates only his own profile; Alice stays untouched.
    updated_bob = client.patch(
        "/api/profile",
        json={
            "name": "Bob Updated",
            "city": "Chennai",
            "diet": "eggetarian",
            "allergens": ["shellfish", "dairy", "DAIRY"],
            "budget": 1200,
            "default_address": "10 Anna Salai, Chennai",
        },
        headers=bob_headers,
    )
    assert updated_bob.status_code == 200, updated_bob.text
    b_body = updated_bob.json()
    assert b_body["id"] == bob["user"]["id"]
    assert b_body["name"] == "Bob Updated"
    assert b_body["city"] == "Chennai"
    assert b_body["diet"] == "egg"
    assert b_body["allergens"] == ["dairy", "shellfish"]
    assert b_body["budget"] == 1200
    assert b_body["default_address"] == "10 Anna Salai, Chennai"

    still_alice = client.get("/api/profile", headers=alice_headers).json()
    assert still_alice["name"] == "Alice"
    assert still_alice["city"] == "Bengaluru"
    assert still_alice["allergens"] == ["peanut"]


def test_unknown_allergen_and_invalid_diet_rejected(api_env):
    client, _ = api_env

    bad_allergen = _register(client, email="x1@example.com", allergens=["sesame"])
    assert bad_allergen.status_code == 400
    assert "sesame" in bad_allergen.json()["detail"]

    bad_diet = _register(client, email="x2@example.com", diet="keto")
    assert bad_diet.status_code == 422

    ok = _register(client, email="valid@example.com").json()
    headers = {"Authorization": f"Bearer {ok['token']}"}

    bad_patch_allergen = client.patch(
        "/api/profile", json={"allergens": ["peanut", "mustard"]}, headers=headers
    )
    assert bad_patch_allergen.status_code == 400
    assert "mustard" in bad_patch_allergen.json()["detail"]

    bad_patch_diet = client.patch("/api/profile", json={"diet": "vegan"}, headers=headers)
    assert bad_patch_diet.status_code == 422

    bad_eval_allergen = client.post(
        "/api/eval/token",
        json={"profile": {"diet": "veg", "allergens": ["kiwi"], "city": "Delhi"}},
    )
    assert bad_eval_allergen.status_code == 400

    bad_eval_diet = client.post(
        "/api/eval/token",
        json={"profile": {"diet": "carnivore", "allergens": [], "city": "Delhi"}},
    )
    assert bad_eval_diet.status_code == 422


@pytest.mark.parametrize(
    "input_diet, expected_db_diet",
    [
        ("veg", "veg"),
        ("jain", "jain"),
        ("eggetarian", "egg"),
        ("nonveg", "nonveg"),
    ],
)
def test_eval_token_endpoint_supports_all_four_diets(
    api_env, input_diet, expected_db_diet
):
    client, factory = api_env
    res = client.post(
        "/api/eval/token",
        json={
            "profile": {
                "diet": input_diet,
                "allergens": ["dairy"] if input_diet != "jain" else [],
                "city": "Hyderabad",
                "budget": 500,
            }
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["token"].startswith("twg_")
    assert body["token_type"] == "bearer"
    assert body["user"]["diet"] == expected_db_diet
    assert body["user"]["city"] == "Hyderabad"
    assert body["user"]["budget"] == 500
    assert "password_hash" not in body["user"]
    assert "token_hash" not in body

    # Token must work immediately on authenticated API requests.
    headers = {"Authorization": f"Bearer {body['token']}"}
    profile_res = client.get("/api/profile", headers=headers)
    assert profile_res.status_code == 200
    assert profile_res.json()["id"] == body["user"]["id"]

    # Database must store only the SHA-256 hash of the raw token.
    with session_scope(factory) as session:
        token_row = session.get(AuthToken, body["token_id"])
        assert token_row is not None
        assert token_row.token_hash != body["token"]
        assert token_row.token_hash == hash_token(body["token"])


def test_eval_token_creates_distinct_isolated_users(api_env):
    client, _ = api_env
    payload = {"profile": {"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 500}}
    first = client.post("/api/eval/token", json=payload).json()
    second = client.post("/api/eval/token", json=payload).json()

    assert first["user"]["id"] != second["user"]["id"]
    assert first["user"]["email"] != second["user"]["email"]
    assert first["token"] != second["token"]
