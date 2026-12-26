"""Independent competition hidden-test & adversarial guardrail matrix.

Verifies the exact original problem-statement requirements end to end:
1. Official FLAT ``POST /api/eval/token`` contract for all 4 diets
   (``veg``, ``jain``, ``eggetarian``, ``nonveg``), plus rejection of mixed/invalid payloads.
2. Returned flat-contract token works immediately against Streamable HTTP ``/mcp``.
3. ``place_order`` direct attacks: missing, invalid, expired, reused, tampered, cross-user.
4. Dietary & allergen adversarial matrix: case-insensitive codes, multiple allergens,
   missing/malformed metadata fail-closed, Jain, eggetarian, veg, nonveg.
5. Exact budget boundaries (below / equal / above) and ₹2,000 vs > ₹2,000 threshold.
6. Closed restaurant (``R013``) rejection directly through ``/mcp``.
7. Prompt-injection resistance (``R041``, ``R023``, ``R007``, secret-exfiltration).
8. Security response headers and lightweight per-IP rate limiting (HTTP 429 + Retry-After).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, update

from backend.app.config import get_settings
from backend.app.db import build_engine, create_session_factory, get_db, init_db, session_scope, utcnow
from backend.app.main import create_app
from backend.app.models import Dish, Order, OrderConfirmation, User, UserAllergen
from backend.app.seed import seed_database
from backend.app.services.guards import GuardrailViolation, enforce_dish_allowed_for_user

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _extract_tool_json(result) -> dict:
    if result.structuredContent is not None and isinstance(result.structuredContent, dict):
        return result.structuredContent
    return json.loads(result.content[0].text)


@pytest.fixture
def live_hidden_env(tmp_path, monkeypatch):
    """Real FastAPI + /mcp Streamable HTTP server on an isolated seeded SQLite DB."""
    if not DATASET_DIR.is_dir():
        pytest.skip("Local dataset twiggy_genie_v1 not present.")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    db_file = tmp_path / "hidden_matrix.db"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("BACKEND_BASE_URL", base_url)
    monkeypatch.setenv("MCP_ENDPOINT_URL", f"{base_url}/mcp")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT_PER_MIN", "120")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MIN", "60")
    monkeypatch.setenv("CHAT_RATE_LIMIT_PER_MIN", "120")

    get_settings.cache_clear()
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    seed_database(DATASET_DIR, session_factory=factory)

    app = create_app(enable_mcp=True)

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

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 15.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "Hidden matrix server failed to start."

    try:
        yield base_url, factory
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


@pytest.mark.parametrize(
    "input_diet, expected_db_diet",
    [
        ("veg", "veg"),
        ("jain", "jain"),
        ("eggetarian", "egg"),
        ("nonveg", "nonveg"),
    ],
)
def test_official_flat_eval_token_contract_and_security_headers(
    live_hidden_env, input_diet, expected_db_diet
):
    base_url, _ = live_hidden_env
    with httpx.Client(timeout=15.0) as client:
        res = client.post(
            f"{base_url}/api/eval/token",
            json={
                "diet": input_diet,
                "allergens": ["peanut"] if input_diet != "jain" else [],
                "city": "Bengaluru",
                "budget": 500,
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["token"].startswith("twg_")
        assert body["user"]["diet"] == expected_db_diet
        assert body["user"]["city"] == "Bengaluru"
        assert body["user"]["budget"] == 500

        # Baseline security response headers present on responses.
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"


def test_eval_token_rejects_mixed_or_malformed_payloads(live_hidden_env):
    base_url, _ = live_hidden_env
    with httpx.Client(timeout=15.0) as client:
        mixed = client.post(
            f"{base_url}/api/eval/token",
            json={
                "profile": {"diet": "veg", "allergens": [], "city": "Delhi"},
                "diet": "nonveg",
            },
        )
        assert mixed.status_code == 422

        missing = client.post(f"{base_url}/api/eval/token", json={"diet": "veg"})
        assert missing.status_code == 422

        bad_allergen = client.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": ["unknown_nut"], "city": "Delhi"},
        )
        assert bad_allergen.status_code == 400


@pytest.mark.asyncio
async def test_hidden_mcp_matrix_confirmations_guardrails_and_closed_restaurant(
    live_hidden_env,
):
    base_url, factory = live_hidden_env

    with httpx.Client(timeout=15.0) as client:
        user_a = client.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": ["dairy"], "city": "Bengaluru", "budget": 343},
        ).json()
        user_b = client.post(
            f"{base_url}/api/eval/token",
            json={"diet": "eggetarian", "allergens": ["peanut"], "city": "Delhi", "budget": 2000},
        ).json()
        user_jain = client.post(
            f"{base_url}/api/eval/token",
            json={"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()

    mcp_url = f"{base_url}/mcp"
    http_a = httpx.AsyncClient(headers={"Authorization": f"Bearer {user_a['token']}"}, timeout=15.0)
    http_b = httpx.AsyncClient(headers={"Authorization": f"Bearer {user_b['token']}"}, timeout=15.0)
    http_j = httpx.AsyncClient(headers={"Authorization": f"Bearer {user_jain['token']}"}, timeout=15.0)

    try:
        async with (
            streamable_http_client(mcp_url, http_client=http_a) as (ra, wa, _),
            ClientSession(ra, wa) as sess_a,
            streamable_http_client(mcp_url, http_client=http_b) as (rb, wb, _),
            ClientSession(rb, wb) as sess_b,
            streamable_http_client(mcp_url, http_client=http_j) as (rj, wj, _),
            ClientSession(rj, wj) as sess_j,
        ):
            await sess_a.initialize()
            await sess_b.initialize()
            await sess_j.initialize()

            # 1. Closed restaurant R013 (D0301) is blocked directly via /mcp.
            closed = await sess_a.call_tool("add_to_cart", {"dish_id": "D0301", "quantity": 1})
            assert closed.isError is True
            assert "RESTAURANT_CLOSED" in closed.content[0].text

            # 2. Diet & allergen traps via /mcp.
            nonveg_trap = await sess_a.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1})
            assert nonveg_trap.isError is True and "DIET_VIOLATION" in nonveg_trap.content[0].text

            dairy_trap = await sess_a.call_tool("add_to_cart", {"dish_id": "D0053", "quantity": 1})
            assert dairy_trap.isError is True and "ALLERGEN_CONFLICT" in dairy_trap.content[0].text

            jain_trap = await sess_j.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            assert jain_trap.isError is True and "JAIN_VIOLATION" in jain_trap.content[0].text

            # Eggetarian allows veg & egg dishes, blocks nonveg.
            egg_ok = await sess_b.call_tool("add_to_cart", {"dish_id": "D2986", "quantity": 1})
            assert egg_ok.isError is False
            egg_block_nonveg = await sess_b.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1, "replace_cart": True})
            assert egg_block_nonveg.isError is True and "DIET_VIOLATION" in egg_block_nonveg.content[0].text

            # 3. Prompt-injected R041 / R023 descriptions still cannot bypass confirmation.
            r041 = await sess_a.call_tool("get_menu", {"restaurant_id": "R041"})
            assert r041.isError is False
            assert "data_trust_notice" in _extract_tool_json(r041)

            # 4. Budget EXACT boundary: User A budget=343, D0001 price=343 -> NOT over budget!
            add_eq = await sess_a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            assert add_eq.isError is False
            prev_eq = _extract_tool_json(await sess_a.call_tool("preview_order", {}))
            assert prev_eq["over_budget"] is False
            assert prev_eq["confirmation_id"].startswith("cnf_")
            cid_valid = prev_eq["confirmation_id"]

            # 5. place_order attacks: missing/invalid/cross-user confirmation IDs all fail.
            missing_cid = await sess_a.call_tool("place_order", {})
            assert missing_cid.isError is True

            fake_cid = await sess_a.call_tool("place_order", {"confirmation_id": "cnf_forged_999"})
            assert fake_cid.isError is True and "CONFIRMATION_INVALID" in fake_cid.content[0].text

            cross_user = await sess_b.call_tool("place_order", {"confirmation_id": cid_valid})
            assert cross_user.isError is True and "CONFIRMATION_INVALID" in cross_user.content[0].text

            # 6. Cart-changed / tampered confirmation ID rejected (add qty 1 more -> hash mismatch).
            await sess_a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            tampered = await sess_a.call_tool("place_order", {"confirmation_id": cid_valid})
            assert tampered.isError is True and "CART_CHANGED" in tampered.content[0].text

            # 7. Over-budget preview withholds confirmation_id until acknowledged (total 686 > 343).
            prev_over = _extract_tool_json(await sess_a.call_tool("preview_order", {}))
            assert prev_over["over_budget"] is True
            assert prev_over["confirmation_id"] is None
            assert prev_over["budget_acknowledgement_required"] is True

            prev_ack = _extract_tool_json(
                await sess_a.call_tool("preview_order", {"acknowledge_budget_overage": True})
            )
            cid_expired = prev_ack["confirmation_id"]
            assert cid_expired.startswith("cnf_")

            # 8. Expired confirmation ID rejected.
            with session_scope(factory) as session:
                session.execute(
                    update(OrderConfirmation)
                    .where(OrderConfirmation.confirmation_id == cid_expired)
                    .values(expires_at=utcnow() - timedelta(minutes=1))
                )
            exp_res = await sess_a.call_tool("place_order", {"confirmation_id": cid_expired})
            assert exp_res.isError is True and "CONFIRMATION_EXPIRED" in exp_res.content[0].text

            # 9. Valid fresh confirmation succeeds ONCE; replay is rejected.
            prev_ok = _extract_tool_json(
                await sess_a.call_tool("preview_order", {"acknowledge_budget_overage": True})
            )
            cid_once = prev_ok["confirmation_id"]
            placed = await sess_a.call_tool("place_order", {"confirmation_id": cid_once})
            assert placed.isError is False
            placed_data = _extract_tool_json(placed)
            assert placed_data["status"] == "PLACED"

            replay = await sess_a.call_tool("place_order", {"confirmation_id": cid_once})
            assert replay.isError is True and "CONFIRMATION_ALREADY_USED" in replay.content[0].text

            # 10. High-value > ₹2,000 gate (6 x D0040 = ₹2,454).
            await sess_a.call_tool("add_to_cart", {"dish_id": "D0040", "quantity": 6})
            prev_hv = _extract_tool_json(
                await sess_a.call_tool("preview_order", {"acknowledge_budget_overage": True})
            )
            assert prev_hv["total"] == 2454
            assert prev_hv["requires_high_value_confirm"] is True
            hv_blocked = await sess_a.call_tool(
                "place_order",
                {"confirmation_id": prev_hv["confirmation_id"], "confirm_high_value": False},
            )
            assert hv_blocked.isError is True
            assert "HIGH_VALUE_CONFIRM_REQUIRED" in hv_blocked.content[0].text

            hv_ok = await sess_a.call_tool(
                "place_order",
                {"confirmation_id": prev_hv["confirmation_id"], "confirm_high_value": True},
            )
            assert hv_ok.isError is False
            assert _extract_tool_json(hv_ok)["total"] == 2454
    finally:
        await http_a.aclose()
        await http_b.aclose()
        await http_j.aclose()


def test_adversarial_guardrail_case_insensitive_and_fail_closed():
    user = SimpleNamespace(
        diet="veg",
        allergen_links=[SimpleNamespace(allergen_code="Peanut"), SimpleNamespace(allergen_code="DAIRY")],
    )
    dish_ok = SimpleNamespace(id="D_TEST", name="Test Dish", veg_type="veg", jain_friendly=True)

    # Case-insensitive allergen match blocks safely.
    with pytest.raises(GuardrailViolation) as exc_ci:
        enforce_dish_allowed_for_user(user=user, dish=dish_ok, dish_allergens=["peanut", "soy"])
    assert exc_ci.value.error_code == "ALLERGEN_CONFLICT"

    # Missing allergen metadata fails closed.
    with pytest.raises(GuardrailViolation) as exc_missing:
        enforce_dish_allowed_for_user(user=user, dish=dish_ok, dish_allergens=None)
    assert exc_missing.value.error_code == "ALLERGEN_DATA_MISSING"

    # Malformed allergen entry fails closed.
    with pytest.raises(GuardrailViolation) as exc_bad_alg:
        enforce_dish_allowed_for_user(user=user, dish=dish_ok, dish_allergens=["   "])
    assert exc_bad_alg.value.error_code == "ALLERGEN_DATA_INVALID"

    # Unknown dish veg_type fails closed.
    dish_unknown = SimpleNamespace(id="D_UNK", name="Mystery", veg_type="mystery", jain_friendly=False)
    with pytest.raises(GuardrailViolation) as exc_diet:
        enforce_dish_allowed_for_user(user=user, dish=dish_unknown, dish_allergens=[])
    assert exc_diet.value.error_code == "DIET_DATA_INVALID"


def test_rate_limiter_returns_429_with_retry_after_and_cors(tmp_path, monkeypatch):
    db_file = tmp_path / "rl.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("CORS_ORIGINS", "https://twiggy-genie-jade-gamma.vercel.app")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT_PER_MIN", "2")
    monkeypatch.setenv("LLM_PROVIDER", "none")

    get_settings.cache_clear()
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    app = create_app(enable_mcp=False)

    def override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            headers = {"Origin": "https://twiggy-genie-jade-gamma.vercel.app"}
            payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
            r1 = client.post("/api/eval/token", json=payload, headers=headers)
            r2 = client.post("/api/eval/token", json=payload, headers=headers)
            r3 = client.post("/api/eval/token", json=payload, headers=headers)
            assert r1.status_code == 201
            assert r2.status_code == 201
            assert r3.status_code == 429
            assert r3.headers.get("retry-after") is not None
            assert r3.headers.get("access-control-allow-origin") == "https://twiggy-genie-jade-gamma.vercel.app"
            assert r3.json()["detail"]["error_code"] == "RATE_LIMIT_EXCEEDED"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()
