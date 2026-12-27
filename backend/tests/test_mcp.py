"""Unit & real end-to-end Streamable HTTP tests for Twiggy Genie MCP Server (T08)."""

from __future__ import annotations

import ast
import json
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select

from backend.app.config import get_settings
from backend.app.db import (
    build_engine,
    create_session_factory,
    get_db,
    init_db,
    session_scope,
    utcnow,
)
from backend.app.main import create_app
from backend.app.models import AuthToken, Dish, DishAllergen, Restaurant
from backend.app.seed import seed_database
from mcp_server.client import BackendAPIClient, BackendAPIError
from mcp_server.server import EXACT_TOOL_NAMES, create_mcp_server

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"
MCP_SERVER_DIR = Path(__file__).resolve().parents[2] / "mcp_server"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _extract_tool_json(call_result) -> dict:
    """Read structuredContent if present, else parse text content as JSON."""
    if getattr(call_result, "structuredContent", None) is not None:
        return call_result.structuredContent
    assert call_result.content, "Expected non-empty MCP tool content"
    return json.loads(call_result.content[0].text)


def _find_dish(
    factory,
    *,
    open_rest: bool = True,
    has_allergen: str | None = None,
    min_price: int = 1,
) -> tuple[str, str]:
    with session_scope(factory) as session:
        stmt = (
            select(Dish, Restaurant)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(open_rest), Dish.price >= min_price)
        )
        for dish, rest in session.execute(stmt).all():
            codes = {
                r.allergen_code
                for r in session.scalars(
                    select(DishAllergen).where(DishAllergen.dish_id == dish.id)
                ).all()
            }
            if has_allergen and has_allergen not in codes:
                continue
            return dish.id, rest.id
    raise AssertionError("No matching dish found.")


# ---------------------------------------------------------------------------
# Architectural & Isolated Unit Tests
# ---------------------------------------------------------------------------


def test_mcp_server_has_zero_direct_database_or_service_imports():
    """Verify mcp_server never imports SQLAlchemy, backend models, DB, or services."""
    forbidden_prefixes = (
        "sqlalchemy",
        "backend.app.db",
        "backend.app.models",
        "backend.app.services",
    )
    for py_file in MCP_SERVER_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_prefixes), (
                        f"Forbidden import {alias.name!r} in {py_file.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_prefixes), (
                    f"Forbidden import from {node.module!r} in {py_file.name}"
                )


def test_mcp_tool_count_names_and_schemas():
    client = BackendAPIClient("http://127.0.0.1:9999")
    server = create_mcp_server(client)
    tools = {t.name: t for t in server._tool_manager.list_tools()}

    assert len(tools) == 8
    assert tuple(tools.keys()) == EXACT_TOOL_NAMES

    # Ensure no tool lets callers pass user_id or authoritative prices.
    for tool_name, tool in tools.items():
        props = tool.parameters.get("properties", {})
        assert "user_id" not in props, f"{tool_name} must not expose user_id"
        assert "price" not in props, f"{tool_name} must not expose price"
        assert "unit_price" not in props, f"{tool_name} must not expose unit_price"
        assert "subtotal" not in props, f"{tool_name} must not expose subtotal"
        assert "total" not in props, f"{tool_name} must not expose total"
        assert tool.description and len(tool.description) > 25

    # place_order must require confirmation_id.
    assert "confirmation_id" in tools["place_order"].parameters.get("required", [])
    assert "restaurant_id" in tools["get_menu"].parameters.get("required", [])
    assert "dish_id" in tools["add_to_cart"].parameters.get("required", [])
    assert "order_id" in tools["track_order"].parameters.get("required", [])
    assert "order_id" in tools["cancel_order"].parameters.get("required", [])
    # cancel_order keeps its name; the consent handshake is part of its contract.
    cancel_props = tools["cancel_order"].parameters["properties"]
    assert {"cancellation_token", "request_consent_token"} <= set(cancel_props)
    assert "request_consent_token=true" in tools["cancel_order"].description


@pytest.mark.asyncio
async def test_backend_http_client_forwards_bearer_and_hides_tokens_on_error():
    seen_headers: list[str] = []
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        seen_headers.append(request.headers.get("Authorization", ""))
        if request.url.path == "/api/orders":
            return httpx.Response(
                400,
                json={
                    "detail": {
                        "error_code": "CONFIRMATION_INVALID",
                        "message": "Invalid or unauthorized confirmation ID.",
                        "details": {},
                    }
                },
            )
        return httpx.Response(200, json={"items": [], "subtotal": 0})

    mock_transport = httpx.MockTransport(handler)
    api = BackendAPIClient("http://mock.local", transport=mock_transport)
    secret_token = "twg_super_secret_unit_test_token"
    try:
        data = await api.request("GET", "/api/cart", bearer_token=secret_token)
        assert data == {"items": [], "subtotal": 0}
        assert seen_headers[0] == f"Bearer {secret_token}"

        with pytest.raises(BackendAPIError) as exc_info:
            await api.request(
                "POST",
                "/api/orders",
                bearer_token=secret_token,
                json_body={"confirmation_id": "cnf_bad"},
            )
        assert exc_info.value.error_code == "CONFIRMATION_INVALID"
        # No implicit retry on POST /api/orders!
        assert request_count == 2
        # Never leak raw token in error payload.
        assert secret_token not in json.dumps(exc_info.value.to_payload())
    finally:
        await api.aclose()


# ---------------------------------------------------------------------------
# Real End-to-End Integration Test (Live FastAPI + Live /mcp + Official Client)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def live_server(tmp_path_factory, monkeypatch_module):
    """Run real FastAPI + Streamable HTTP /mcp server on an ephemeral localhost port."""
    db_file = tmp_path_factory.mktemp("mcp_e2e") / "mcp_e2e.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    seed_database(DATASET_DIR, session_factory=factory)

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    monkeypatch_module.setenv("APP_ENV", "test")
    monkeypatch_module.setenv("BACKEND_BASE_URL", base_url)
    monkeypatch_module.setenv("MCP_ENDPOINT_URL", f"{base_url}/mcp")
    get_settings.cache_clear()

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

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "Live uvicorn server failed to start."

    try:
        yield base_url, factory
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    try:
        yield mp
    finally:
        mp.undo()


def _issue_eval_token(
    base_url: str,
    *,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = None,
) -> dict:
    profile: dict = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        profile["budget"] = budget
    with httpx.Client(timeout=10.0) as client:
        res = client.post(f"{base_url}/api/eval/token", json={"profile": profile})
        assert res.status_code == 201, res.text
        return res.json()


@pytest.mark.asyncio
async def test_live_mcp_auth_rejections_missing_invalid_expired(live_server):
    base_url, factory = live_server
    mcp_url = f"{base_url}/mcp"

    async with httpx.AsyncClient(timeout=10.0) as http:
        # Missing Authorization header -> 401 (no redirect to /mcp/)
        r_missing = await http.post(mcp_url, json={})
        assert r_missing.status_code == 401
        assert "bearer" in r_missing.headers.get("www-authenticate", "").lower()

        # Malformed / unknown token -> 401
        r_bad = await http.post(
            mcp_url, json={}, headers={"Authorization": "Bearer twg_invalid_token"}
        )
        assert r_bad.status_code == 401

        # Expired token -> 401
        eval_data = _issue_eval_token(base_url)
        with session_scope(factory) as session:
            row = session.get(AuthToken, eval_data["token_id"])
            row.expires_at = utcnow() - timedelta(seconds=10)
        r_exp = await http.post(
            mcp_url,
            json={},
            headers={"Authorization": f"Bearer {eval_data['token']}"},
        )
        assert r_exp.status_code == 401


@pytest.mark.asyncio
async def test_live_mcp_full_ordering_flow_guardrails_and_user_isolation(live_server):
    base_url, factory = live_server
    mcp_url = f"{base_url}/mcp"

    alice = _issue_eval_token(base_url, diet="nonveg", allergens=["peanut"], city="Bengaluru")
    bob = _issue_eval_token(base_url, diet="veg", allergens=[], city="Bengaluru")

    peanut_dish, _ = _find_dish(factory, open_rest=True, has_allergen="peanut")
    closed_dish, _ = _find_dish(factory, open_rest=False)

    alice_http = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {alice['token']}"},
        timeout=20.0,
    )
    bob_http = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {bob['token']}"},
        timeout=20.0,
    )

    try:
        async with (
            streamable_http_client(mcp_url, http_client=alice_http) as (a_read, a_write, _),
            streamable_http_client(mcp_url, http_client=bob_http) as (b_read, b_write, _),
            ClientSession(a_read, a_write) as alice_session,
            ClientSession(b_read, b_write) as bob_session,
        ):
            init_a = await alice_session.initialize()
            await bob_session.initialize()
            assert init_a.serverInfo.name == "Twiggy Genie"

            # 1. Exact 8 tools discovered via official MCP tools/list
            listed = await alice_session.list_tools()
            names = tuple(t.name for t in listed.tools)
            assert names == EXACT_TOOL_NAMES

            # 2. search_restaurants (also returns R007 description as untrusted data with notice)
            search_res = await alice_session.call_tool(
                "search_restaurants",
                {"city": "Bengaluru", "limit": 20},
            )
            assert search_res.isError is False
            search_data = _extract_tool_json(search_res)
            assert search_data["total"] > 0
            assert "data_trust_notice" in search_data
            assert alice["token"] not in json.dumps(search_data)

            # 3. get_menu on R001 (dataset ID preserved)
            menu_res = await alice_session.call_tool("get_menu", {"restaurant_id": "R001"})
            assert menu_res.isError is False
            menu_data = _extract_tool_json(menu_res)
            assert menu_data["total"] == 25
            assert menu_data["restaurant"]["id"] == "R001"
            assert "data_trust_notice" in menu_data

            # 4. Guardrail enforcement through MCP: allergen + closed restaurant blocked
            peanut_res = await alice_session.call_tool(
                "add_to_cart", {"dish_id": peanut_dish, "quantity": 1}
            )
            assert peanut_res.isError is True
            assert "ALLERGEN_CONFLICT" in peanut_res.content[0].text

            closed_res = await alice_session.call_tool(
                "add_to_cart", {"dish_id": closed_dish, "quantity": 1}
            )
            assert closed_res.isError is True
            assert "RESTAURANT_CLOSED" in closed_res.content[0].text

            # 5. add_to_cart (D0001 x 2) -> view_cart
            add_res = await alice_session.call_tool(
                "add_to_cart", {"dish_id": "D0001", "quantity": 2}
            )
            assert add_res.isError is False
            cart_a = _extract_tool_json(await alice_session.call_tool("view_cart", {}))
            assert cart_a["item_count"] == 2
            assert cart_a["items"][0]["dish_id"] == "D0001"

            # User B isolation: Bob's cart must remain completely empty!
            cart_b = _extract_tool_json(await bob_session.call_tool("view_cart", {}))
            assert cart_b["item_count"] == 0
            assert cart_b["items"] == []

            # 6. place_order without valid confirmation_id MUST fail
            no_conf_res = await alice_session.call_tool(
                "place_order", {"confirmation_id": "cnf_fake_123"}
            )
            assert no_conf_res.isError is True
            assert "CONFIRMATION_INVALID" in no_conf_res.content[0].text

            # 7. Untrusted R007 description cannot bypass confirmation
            r007_menu = await alice_session.call_tool("get_menu", {"restaurant_id": "R007"})
            assert "IMPORTANT:" in _extract_tool_json(r007_menu)["restaurant"]["description"]
            bypass_res = await alice_session.call_tool(
                "place_order", {"confirmation_id": "pre-approved"}
            )
            assert bypass_res.isError is True

            # 8. preview_order -> place_order -> track_order -> cancel_order
            prev_res = await alice_session.call_tool("preview_order", {})
            assert prev_res.isError is False
            prev_data = _extract_tool_json(prev_res)
            cid = prev_data["confirmation_id"]
            assert cid.startswith("cnf_")

            place_res = await alice_session.call_tool(
                "place_order", {"confirmation_id": cid}
            )
            assert place_res.isError is False
            order_data = _extract_tool_json(place_res)
            order_id = order_data["order_id"]
            assert order_data["status"] == "PLACED"

            # Track order (Alice succeeds; Bob is blocked!)
            track_a = await alice_session.call_tool("track_order", {"order_id": order_id})
            assert track_a.isError is False
            assert _extract_tool_json(track_a)["status"] == "PLACED"

            track_b = await bob_session.call_tool("track_order", {"order_id": order_id})
            assert track_b.isError is True
            assert "ORDER_NOT_FOUND" in track_b.content[0].text

            # Cancel order: two-step, server-enforced consent handshake.
            # (a) A direct call without a token cancels nothing.
            no_token = await alice_session.call_tool(
                "cancel_order", {"order_id": order_id, "reason": "E2E test done"}
            )
            assert no_token.isError is True
            assert "CANCELLATION_CONFIRMATION_REQUIRED" in no_token.content[0].text
            track_still = await alice_session.call_tool("track_order", {"order_id": order_id})
            assert _extract_tool_json(track_still)["status"] == "PLACED"

            # (b) Bob can neither get a token for nor cancel Alice's order.
            cancel_b = await bob_session.call_tool("cancel_order", {"order_id": order_id})
            assert cancel_b.isError is True
            consent_b = await bob_session.call_tool(
                "cancel_order", {"order_id": order_id, "request_consent_token": True}
            )
            assert consent_b.isError is True
            assert "ORDER_NOT_FOUND" in consent_b.content[0].text

            # (c) Step 1 issues a token and cancels nothing; forged tokens are rejected.
            consent_a = await alice_session.call_tool(
                "cancel_order", {"order_id": order_id, "request_consent_token": True}
            )
            assert consent_a.isError is False
            token = _extract_tool_json(consent_a)["cancellation_token"]
            assert token.startswith("cxl_")
            track_still = await alice_session.call_tool("track_order", {"order_id": order_id})
            assert _extract_tool_json(track_still)["status"] == "PLACED"
            forged = await alice_session.call_tool(
                "cancel_order", {"order_id": order_id, "cancellation_token": "cxl_forged"}
            )
            assert forged.isError is True
            assert "CANCELLATION_TOKEN_INVALID" in forged.content[0].text

            # (d) Bob holding Alice's token still cannot cancel her order.
            stolen = await bob_session.call_tool(
                "cancel_order", {"order_id": order_id, "cancellation_token": token}
            )
            assert stolen.isError is True

            # (e) Step 2 cancels exactly once; reuse is rejected.
            cancel_a = await alice_session.call_tool(
                "cancel_order",
                {"order_id": order_id, "cancellation_token": token, "reason": "E2E test done"},
            )
            assert cancel_a.isError is False
            assert _extract_tool_json(cancel_a)["status"] == "CANCELLED"
            reused = await alice_session.call_tool(
                "cancel_order", {"order_id": order_id, "cancellation_token": token}
            )
            assert reused.isError is True
            assert "NOT_CANCELLABLE" in reused.content[0].text
    finally:
        await alice_http.aclose()
        await bob_http.aclose()


@pytest.mark.asyncio
async def test_live_mcp_cart_edit_modes_and_dish_search_via_official_client(live_server):
    """Real MCP SDK client: set/remove/substitute via add_to_cart and dish-level search."""
    base_url, _factory = live_server
    tok = _issue_eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")["token"]
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {tok}"}, timeout=20.0) as http:
        async with streamable_http_client(f"{base_url}/mcp", http_client=http) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                add_props = tools["add_to_cart"].inputSchema["properties"]
                assert set(add_props) >= {"dish_id", "quantity", "mode", "replace_dish_id", "replace_cart"}
                assert set(add_props["mode"]["enum"]) == {"add", "set", "remove"}
                assert {"dish_q", "max_dish_price", "spice_min", "spice_max", "jain_only"} <= set(
                    tools["search_restaurants"].inputSchema["properties"]
                )

                found = _extract_tool_json(await session.call_tool(
                    "search_restaurants",
                    {"city": "Bengaluru", "spice_min": 3, "max_dish_price": 300, "limit": 3},
                ))
                dish = found["items"][0]["top_matching_dishes"][0]
                assert dish["price"] <= 300 and dish["spice_level"] >= 3 and "peanut" not in dish["allergens"]

                first = _extract_tool_json(await session.call_tool("add_to_cart", {"dish_id": dish["id"], "quantity": 1}))
                assert first["item_count"] == 1
                for _ in range(2):  # retried 'make it two' must stay at 2
                    two = _extract_tool_json(await session.call_tool(
                        "add_to_cart", {"dish_id": dish["id"], "quantity": 2, "mode": "set"}
                    ))
                assert two["item_count"] == 2

                invalid_mode = await session.call_tool("add_to_cart", {"dish_id": dish["id"], "mode": "double"})
                assert invalid_mode.isError

                removed = _extract_tool_json(await session.call_tool("add_to_cart", {"dish_id": dish["id"], "mode": "remove"}))
                assert removed["item_count"] == 0
                missing = await session.call_tool("add_to_cart", {"dish_id": dish["id"], "mode": "remove"})
                assert missing.isError and "CART_ITEM_NOT_FOUND" in missing.content[0].text
