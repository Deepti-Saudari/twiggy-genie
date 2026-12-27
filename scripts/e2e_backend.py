"""Isolated backend launcher for Playwright browser E2E tests (T13).

Runs the REAL FastAPI commerce backend + REAL ``/mcp`` Streamable HTTP server +
REAL ``POST /api/chat`` SSE endpoint against an isolated temporary SQLite DB
seeded from ``twiggy_genie_v1/``. Uses a deterministic scripted LLM driver so
no external API key is needed and never fabricates SSE events or tool results.

A test-only ``GET /__e2e/orders`` route is attached ONLY by this script (never
in production ``backend/app/main.py``) so Playwright can verify actual DB rows.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import uvicorn
from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _extract_last_tool_payload(messages: list[Any], tool_name: str) -> dict[str, Any] | None:
    marker_start = "<untrusted_catalog_data"
    marker_end = "</untrusted_catalog_data>"
    for msg in reversed(messages):
        if msg.role == "tool" and msg.tool_name == tool_name:
            content = msg.content
            if marker_start in content and marker_end in content:
                inner = content.split(">", 1)[1].rsplit(marker_end, 1)[0].strip()
                try:
                    parsed = json.loads(inner)
                    if isinstance(parsed, dict):
                        return parsed
                except ValueError:
                    return None
    return None


def main() -> int:
    port = int(os.environ.get("E2E_BACKEND_PORT", "8001"))
    dataset_dir = Path(os.environ.get("DATASET_DIR", str(REPO_ROOT / "twiggy_genie_v1")))
    base_url = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory(prefix="twiggy_e2e_") as tmp_dir:
        db_file = Path(tmp_dir) / "e2e.db"
        os.environ["APP_ENV"] = "test"
        os.environ["DATABASE_URL"] = f"sqlite:///{db_file}"
        os.environ["BACKEND_BASE_URL"] = base_url
        os.environ["MCP_ENDPOINT_URL"] = f"{base_url}/mcp"
        # Test harness only: allow the port Playwright actually serves the frontend on
        # (playwright.config.ts passes E2E_FRONTEND_PORT, default 3000).
        frontend_port = os.environ.get("E2E_FRONTEND_PORT", "3000")
        os.environ["CORS_ORIGINS"] = (
            f"http://127.0.0.1:{frontend_port},http://localhost:{frontend_port}"
        )
        os.environ["LLM_PROVIDER"] = "none"
        # Short simulated lifecycle so live-tracking (G3) pushes are observable in-browser.
        # Dispatch (the end of the cancellable window) is kept well past the ~20 s a voice
        # cancellation journey needs, so slow machines don't race the lifecycle timer.
        os.environ.setdefault("ACCEPT_DELAY_SEC", "8")
        os.environ.setdefault("PREP_START_SEC", "12")
        os.environ.setdefault("DISPATCH_SEC", "90")
        os.environ.setdefault("DELIVER_SEC", "120")
        os.environ["WEATHER_ENABLED"] = "false"

        from backend.app.agent.mcp_bridge import DiscoveredMCPTool
        from backend.app.agent.providers import LLMMessage, LLMProvider, LLMResponse, LLMToolCall
        from backend.app.config import get_settings
        from backend.app.db import build_engine, create_session_factory, get_db, init_db, session_scope
        from backend.app.main import create_app
        from backend.app.models import Order
        from backend.app.routers.chat import get_llm_provider_override
        from backend.app.seed import seed_database

        get_settings.cache_clear()
        engine = build_engine(f"sqlite:///{db_file}")
        init_db(engine)
        factory = create_session_factory(engine)
        seed_database(dataset_dir, session_factory=factory)

        class E2EScriptedLLM(LLMProvider):
            def __init__(self) -> None:
                self._state: dict[str, Any] = {
                    "last_user_count": 0,
                    "stage": 0,
                    "last_cid": None,
                    "last_order_id": None,
                }

            async def generate(
                self,
                *,
                system_prompt: str,
                messages: list[LLMMessage],
                tools: list[DiscoveredMCPTool],
            ) -> LLMResponse:
                user_msgs = [m.content for m in messages if m.role == "user"]
                # Stage = tool-call rounds already taken since the latest user message.
                # Derived from this request's own messages, so state never leaks
                # between conversations, users, or Playwright tests.
                last_user_idx = max(
                    (i for i, m in enumerate(messages) if m.role == "user"), default=-1
                )
                derived_stage = sum(
                    1
                    for m in messages[last_user_idx + 1 :]
                    if m.role == "assistant" and m.tool_calls
                )
                self._state["stage"] = derived_stage

                prev = _extract_last_tool_payload(messages, "preview_order")
                if prev and isinstance(prev.get("confirmation_id"), str):
                    self._state["last_cid"] = prev["confirmation_id"]
                placed = _extract_last_tool_payload(messages, "place_order")
                if placed and isinstance(placed.get("order_id"), str):
                    self._state["last_order_id"] = placed["order_id"]

                latest = (user_msgs[-1] if user_msgs else "").lower()
                stage = self._state["stage"]
                self._state["stage"] += 1

                # Simulates the production incident: an eager model calls track_order AND
                # cancel_order as soon as the user mentions changing a placed order. The
                # backend cancellation-consent gate must block the cancel until consent.
                import re as _re

                known_orders = [
                    oid
                    for m in messages
                    if m.role in ("user", "assistant")
                    for oid in _re.findall(r"ORD-[A-Za-z0-9]+", m.content or "")
                ]
                normalized = latest.strip().rstrip(".!?")
                if known_orders and (
                    "change my order" in latest or normalized in ("maybe", "yes cancel it", "yes, cancel it")
                ):
                    oid = known_orders[-1]
                    if stage == 0:
                        # Eagerly asks the server for a cancellation token (handshake step 1).
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall("e2e_track_c", "track_order", {"order_id": oid}),
                                LLMToolCall(
                                    "e2e_eager_consent",
                                    "cancel_order",
                                    {"order_id": oid, "request_consent_token": True},
                                ),
                            ]
                        )
                    cancelled = _extract_last_tool_payload(messages, "cancel_order") or {}
                    if stage == 1 and cancelled.get("cancellation_token"):
                        # Step 2: spend the token issued in this turn.
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_cancel_with_token",
                                    "cancel_order",
                                    {"order_id": oid, "cancellation_token": cancelled["cancellation_token"]},
                                )
                            ]
                        )
                    if cancelled.get("status") == "CANCELLED":
                        return LLMResponse(text=f"Order {oid} has been cancelled.")
                    return LLMResponse(
                        text=(
                            f"Your order {oid} has been placed and can't be edited. "
                            "Would you like me to cancel your current order?"
                        )
                    )

                if latest.startswith("cancel my order"):
                    import re as _re

                    match = _re.search(r"(ORD-[A-Za-z0-9-]+)", user_msgs[-1])
                    if stage == 0 and match:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_cancel_consent",
                                    "cancel_order",
                                    {"order_id": match.group(1), "request_consent_token": True},
                                )
                            ]
                        )
                    cancelled = _extract_last_tool_payload(messages, "cancel_order") or {}
                    if stage == 1 and match and cancelled.get("cancellation_token"):
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_cancel",
                                    "cancel_order",
                                    {
                                        "order_id": match.group(1),
                                        "cancellation_token": cancelled["cancellation_token"],
                                        "reason": "Changed my mind",
                                    },
                                )
                            ]
                        )
                    return LLMResponse(
                        text=f"Order {cancelled.get('order_id', '')} is now {cancelled.get('status', 'unchanged')}."
                    )

                if "find" in latest or "search" in latest or "restaurant" in latest:
                    if stage == 0:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_search",
                                    "search_restaurants",
                                    {"city": "Hyderabad", "veg_only": True, "limit": 5},
                                )
                            ]
                        )
                    found = _extract_last_tool_payload(messages, "search_restaurants") or {}
                    total = found.get("total", 0)
                    return LLMResponse(
                        text=f"I found {total} vegetarian restaurants in Hyderabad via MCP."
                    )

                if "add" in latest or "d0005" in latest or "idli" in latest:
                    if stage == 0:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_add",
                                    "add_to_cart",
                                    {"dish_id": "D0005", "quantity": 1},
                                )
                            ]
                        )
                    if stage == 1:
                        return LLMResponse(
                            tool_calls=[LLMToolCall("e2e_view", "view_cart", {})]
                        )
                    return LLMResponse(
                        text="Added Idli Sambar (D0005) to your cart. Ready to preview your order?"
                    )

                if "acknowledge" in latest and "budget" in latest:
                    if stage == 0:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_preview_ack",
                                    "preview_order",
                                    {"acknowledge_budget_overage": True},
                                )
                            ]
                        )
                    return LLMResponse(
                        text="Budget overage acknowledged. Your updated preview is ready to confirm."
                    )

                if "preview" in latest:
                    if stage == 0:
                        return LLMResponse(
                            tool_calls=[LLMToolCall("e2e_preview", "preview_order", {})]
                        )
                    return LLMResponse(
                        text="Your order preview is ready. Please explicitly confirm or reject it."
                    )

                if "no, do not place" in latest or "reject" in latest:
                    if stage == 0:
                        # Attempt place_order so the real confirmation gate rejects it.
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_denied_place",
                                    "place_order",
                                    {"confirmation_id": self._state["last_cid"] or "cnf_missing"},
                                )
                            ]
                        )
                    return LLMResponse(
                        text="Understood — I have NOT placed the order."
                    )

                if "yes, place the order" in latest:
                    if stage == 0:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_place",
                                    "place_order",
                                    {
                                        "confirmation_id": self._state["last_cid"] or "cnf_missing",
                                        "confirm_high_value": False,
                                    },
                                )
                            ]
                        )
                    if stage == 1 and self._state["last_order_id"]:
                        return LLMResponse(
                            tool_calls=[
                                LLMToolCall(
                                    "e2e_track",
                                    "track_order",
                                    {"order_id": self._state["last_order_id"]},
                                )
                            ]
                        )
                    oid = self._state["last_order_id"] or "unknown"
                    return LLMResponse(
                        text=f"Your order {oid} has been placed and is currently PLACED."
                    )

                return LLMResponse(text="How can I help with your order today?")

        provider = E2EScriptedLLM()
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
        app.dependency_overrides[get_llm_provider_override] = lambda: provider

        @app.get("/__e2e/orders")
        def e2e_orders(user_id: str | None = None) -> dict[str, Any]:
            """Test-only DB inspection route used exclusively by Playwright E2E."""
            with session_scope(factory) as session:
                stmt = select(Order)
                if user_id:
                    stmt = stmt.where(Order.user_id == user_id)
                rows = session.scalars(stmt).all()
                return {
                    "count": len(rows),
                    "orders": [
                        {
                            "id": row.id,
                            "user_id": row.user_id,
                            "restaurant_id": row.restaurant_id,
                            "status": row.status,
                            "total": row.total,
                        }
                        for row in rows
                    ],
                }

        try:
            uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
        finally:
            app.dependency_overrides.clear()
            get_settings.cache_clear()
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
