"""Official Python MCP Streamable HTTP client bridge used by the Genie Agent (T10).

Architectural rule:
- The agent NEVER calls FastAPI commerce endpoints or SQLAlchemy services directly.
- Every restaurant, menu, cart, preview, order, tracking, and cancellation action
  goes strictly through the remote ``/mcp`` Streamable HTTP endpoint using the
  authenticated caller's Bearer token.
"""

from __future__ import annotations

import json
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class MCPBridgeError(Exception):
    """Safe error raised when connecting to or invoking the MCP server fails."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class DiscoveredMCPTool:
    """Tool metadata discovered dynamically from ``/mcp`` via ``tools/list``."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class MCPToolResult:
    """Normalized result returned by an MCP ``tools/call`` invocation."""

    tool_name: str
    is_error: bool
    data: dict[str, Any]
    summary: str


def _parse_call_result(tool_name: str, result: Any) -> MCPToolResult:
    is_error = bool(getattr(result, "isError", False))
    structured = getattr(result, "structuredContent", None)
    data: dict[str, Any]

    if isinstance(structured, dict) and not is_error:
        data = structured
    else:
        content = getattr(result, "content", None) or []
        raw_text = ""
        if content:
            raw_text = str(getattr(content[0], "text", "") or "")
        candidate = raw_text
        prefix = f"Error executing tool {tool_name}: "
        if is_error and candidate.startswith(prefix):
            candidate = candidate[len(prefix) :]
        try:
            parsed = json.loads(candidate) if candidate else {}
            data = parsed if isinstance(parsed, dict) else {"value": parsed}
        except ValueError:
            data = {"message": raw_text or "Tool returned no content."}

    if is_error:
        err_msg = str(data.get("message") or data.get("error_code") or "Tool call failed.")
        summary = f"{tool_name} failed: {err_msg}"
    else:
        if tool_name == "search_restaurants":
            summary = f"Found {data.get('total', len(data.get('items', [])))} restaurant(s)."
        elif tool_name == "get_menu":
            rest = data.get("restaurant") or {}
            summary = f"Loaded {len(data.get('items', []))} menu item(s) from {rest.get('name', 'restaurant')}."
        elif tool_name in ("add_to_cart", "view_cart"):
            summary = f"Cart has {data.get('item_count', 0)} item(s), subtotal ₹{data.get('subtotal', 0)}."
        elif tool_name == "preview_order":
            summary = f"Preview total ₹{data.get('total', 0)}."
        elif tool_name == "place_order":
            summary = f"Order {data.get('order_id', '')} placed (status: {data.get('status', '')})."
        elif tool_name == "cancel_order" and data.get("cancellation_token"):
            summary = (
                f"Cancellation token issued for {data.get('order_id', '')} "
                "(order NOT cancelled yet)."
            )
        elif tool_name in ("track_order", "cancel_order"):
            summary = f"Order {data.get('order_id', '')} status: {data.get('status', '')}."
        else:
            summary = f"{tool_name} completed."

    return MCPToolResult(
        tool_name=tool_name,
        is_error=is_error,
        data=data,
        summary=summary,
    )


class MCPBridge:
    """Async context manager holding one user-scoped Streamable HTTP MCP session."""

    def __init__(
        self,
        mcp_url: str,
        bearer_token: str,
        *,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._mcp_url = mcp_url
        self._bearer_token = bearer_token
        self._timeout_seconds = timeout_seconds
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None

    async def __aenter__(self) -> "MCPBridge":
        stack = AsyncExitStack()
        try:
            http_client = await stack.enter_async_context(
                httpx.AsyncClient(
                    headers={"Authorization": f"Bearer {self._bearer_token}"},
                    timeout=httpx.Timeout(
                        connect=min(5.0, self._timeout_seconds),
                        read=self._timeout_seconds,
                        write=min(10.0, self._timeout_seconds),
                        pool=min(5.0, self._timeout_seconds),
                    ),
                    follow_redirects=False,
                )
            )
            read_stream, write_stream, _ = await stack.enter_async_context(
                streamable_http_client(self._mcp_url, http_client=http_client)
            )
            session = await stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            await session.initialize()
            self._stack = stack
            self._session = session
            return self
        except Exception as exc:
            await stack.aclose()
            raise MCPBridgeError(
                "MCP_CONNECTION_ERROR",
                "Could not connect to the Twiggy Genie MCP server.",
            ) from exc

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = None
        self._session = None

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise MCPBridgeError("MCP_NOT_CONNECTED", "MCP session is not open.")
        return self._session

    async def list_tools(self) -> list[DiscoveredMCPTool]:
        """Discover actual tool definitions from ``/mcp``."""
        session = self._require_session()
        try:
            response = await session.list_tools()
        except Exception as exc:
            raise MCPBridgeError(
                "MCP_LIST_TOOLS_ERROR",
                "Failed to discover tools from the MCP server.",
            ) from exc

        return [
            DiscoveredMCPTool(
                name=tool.name,
                description=tool.description or "",
                input_schema=dict(getattr(tool, "inputSchema", None) or {"type": "object", "properties": {}}),
            )
            for tool in response.tools
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> MCPToolResult:
        """Invoke a discovered MCP tool and return its normalized structured result."""
        session = self._require_session()
        try:
            result = await session.call_tool(name, arguments or {})
        except Exception as exc:
            raise MCPBridgeError(
                "MCP_TOOL_CALL_ERROR",
                f"Failed to invoke MCP tool '{name}'.",
            ) from exc
        return _parse_call_result(name, result)
