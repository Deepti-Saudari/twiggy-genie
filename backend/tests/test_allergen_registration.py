"""Regression tests: allergen registration on a fresh, unseeded database.

Before the fix, the ``allergens`` table was filled only by the dataset import, so on
a fresh local database every allergen (even "dairy") was rejected at registration
as an unknown code. The app now inserts the seven canonical codes at startup
(insert-only); validation of unknown codes is unchanged.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.agent.providers import LLMProviderError, build_llm_provider
from backend.app.config import Settings, get_settings
from backend.app.db import (
    build_engine,
    create_session_factory,
    ensure_canonical_allergens,
    get_db,
    get_engine,
    get_session_factory,
    init_db,
    session_scope,
)
from backend.app.main import create_app
from backend.app.models import Allergen, Restaurant
from backend.app.seed import CANONICAL_ALLERGENS

ALL_SEVEN = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
REPO_ROOT = Path(__file__).resolve().parents[2]


def _client_for(factory) -> tuple[TestClient, object]:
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
    return TestClient(app), app


@pytest.fixture()
def unseeded(tmp_path: Path):
    """A fresh database with tables but NO catalogue or allergen rows (like a new local twiggy.db)."""
    engine = build_engine(f"sqlite:///{tmp_path / 'unseeded.db'}")
    init_db(engine)
    factory = create_session_factory(engine)
    try:
        yield engine, factory
    finally:
        engine.dispose()


def _register(client: TestClient, email: str, allergens: list[str]):
    return client.post(
        "/api/auth/register",
        json={
            "name": "Allergy Tester",
            "email": email,
            "password": "StrongPassword123!",
            "city": "Hyderabad",
            "diet": "veg",
            "allergens": allergens,
            "budget": 500,
        },
    )


def test_unseeded_database_rejected_every_allergen_before_the_fix(unseeded):
    """Documents the root cause: without allergen rows, even a canonical code is 'unknown'."""
    _engine, factory = unseeded
    client, app = _client_for(factory)
    try:
        res = _register(client, "before@example.com", ["dairy"])
        assert res.status_code == 400
        assert "dairy" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("code", ALL_SEVEN)
def test_each_allergen_registers_individually(unseeded, code):
    engine, factory = unseeded
    ensure_canonical_allergens(engine)
    client, app = _client_for(factory)
    try:
        res = _register(client, f"{code}@example.com", [code])
        assert res.status_code == 201, res.text
        assert res.json()["user"]["allergens"] == [code]
    finally:
        app.dependency_overrides.clear()


def test_multiple_allergens_register_together(unseeded):
    engine, factory = unseeded
    ensure_canonical_allergens(engine)
    client, app = _client_for(factory)
    try:
        all_res = _register(client, "all@example.com", list(reversed(ALL_SEVEN)))
        assert all_res.status_code == 201, all_res.text
        assert all_res.json()["user"]["allergens"] == ALL_SEVEN

        # Case and duplicates are normalised, exactly as before.
        some_res = _register(client, "some@example.com", ["Tree_Nut", "peanut", "PEANUT", " soy "])
        assert some_res.status_code == 201, some_res.text
        assert some_res.json()["user"]["allergens"] == ["peanut", "soy", "tree_nut"]
    finally:
        app.dependency_overrides.clear()


def test_unknown_allergens_are_still_rejected(unseeded):
    engine, factory = unseeded
    ensure_canonical_allergens(engine)
    client, app = _client_for(factory)
    try:
        alone = _register(client, "sesame@example.com", ["sesame"])
        assert alone.status_code == 400
        assert "sesame" in alone.json()["detail"]

        mixed = _register(client, "mixed@example.com", ["peanut", "sesame"])
        assert mixed.status_code == 400
        assert "sesame" in mixed.json()["detail"]

        for bad in ("tree nut", "tree-nut", "treenut"):
            res = _register(client, f"{bad.replace(' ', '_')}@example.com", [bad])
            assert res.status_code == 400, bad
    finally:
        app.dependency_overrides.clear()


def test_ensure_canonical_allergens_is_insert_only_and_idempotent(unseeded):
    engine, factory = unseeded
    with session_scope(factory) as session:
        session.add(Allergen(code="peanut", display_name="Groundnut (custom)"))

    assert ensure_canonical_allergens(engine) == 6
    assert ensure_canonical_allergens(engine) == 0

    with session_scope(factory) as session:
        rows = {a.code: a.display_name for a in session.scalars(select(Allergen)).all()}
        assert sorted(rows) == ALL_SEVEN
        assert rows["peanut"] == "Groundnut (custom)"  # existing rows are never updated
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 0  # catalogue untouched


def test_app_startup_inserts_allergens_on_unseeded_database(tmp_path, monkeypatch):
    """The real startup path (non-test APP_ENV) makes registration work without the dataset import."""
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'startup.db'}")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    for cached in (get_settings, get_engine, get_session_factory):
        cached.cache_clear()
    try:
        with TestClient(create_app()) as client:
            res = _register(client, "startup@example.com", ["dairy", "tree_nut"])
            assert res.status_code == 201, res.text
            assert res.json()["user"]["allergens"] == ["dairy", "tree_nut"]
    finally:
        get_engine().dispose()
        for cached in (get_settings, get_engine, get_session_factory):
            cached.cache_clear()


def test_frontend_allergen_codes_match_backend_canonical_codes():
    """The registration form must send exactly the codes the backend accepts."""
    types_ts = (REPO_ROOT / "frontend" / "src" / "lib" / "types.ts").read_text(encoding="utf-8")
    block = re.search(r"ALLERGEN_OPTIONS\s*=\s*\[(.*?)\]\s*as const", types_ts, re.S)
    assert block, "ALLERGEN_OPTIONS not found in frontend/src/lib/types.ts"
    frontend_codes = re.findall(r'code:\s*"([^"]+)"', block.group(1))
    assert sorted(frontend_codes) == sorted(CANONICAL_ALLERGENS) == ALL_SEVEN


@pytest.mark.parametrize(
    ("provider", "field", "env_name"),
    [("gemini", "gemini_api_key", "GEMINI_API_KEY"), ("groq", "groq_api_key", "GROQ_API_KEY")],
)
def test_env_example_placeholder_key_counts_as_missing(provider, field, env_name):
    placeholder = f"your_{provider}_api_key_here"
    with pytest.raises(LLMProviderError) as exc:
        build_llm_provider(Settings(_env_file=None, llm_provider=provider, **{field: placeholder}))
    assert exc.value.error_code == "PROVIDER_MISSING_KEY"
    assert env_name in str(exc.value) and "placeholder" in str(exc.value)
    assert placeholder not in str(exc.value)
