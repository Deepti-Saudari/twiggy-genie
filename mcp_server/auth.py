"""Per-request Bearer-token authentication ASGI middleware for ``/mcp`` (T08).

Contract:
- Every request to ``/mcp`` must include ``Authorization: Bearer <token>``.
- The token is verified directly against the FastAPI backend (``GET /api/auth/me``).
- Missing, malformed, unknown, expired, or revoked tokens receive HTTP 401.
- The verified token is bound strictly to the current async request context
  (``ContextVar``) — never stored globally or inside shared MCP session state.
- Raw tokens are never logged or returned.

Interoperability note:
- This competition contract uses direct per-user Bearer tokens rather than an
  OAuth 2.0 Authorization Server / ``/.well-known/oauth-*`` discovery flow.
"""

from __future__ import annotations

import json
from typing import Any

from mcp_server.client import BackendAPIClient, BackendAPIError
from mcp_server.context import bind_bearer_token


def _parse_bearer(headers: list[tuple[bytes, bytes]]) -> str | None:
    auth_value: str | None = None
    for key, value in headers:
        if key.lower() == b"authorization":
            auth_value = value.decode("latin-1").strip()
            break
    if not auth_value:
        return None
    parts = auth_value.split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        return None
    return parts[1]


async def _send_json_error(
    send: Any,
    status_code: int,
    error_code: str,
    message: str,
    *,
    www_authenticate: bool = False,
) -> None:
    payload = json.dumps(
        {"error_code": error_code, "message": message}
    ).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode("ascii")),
    ]
    if www_authenticate:
        headers.append((b"www-authenticate", b"Bearer"))
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": payload})


class BearerAuthMCPMiddleware:
    """ASGI wrapper validating Bearer tokens via the backend on every ``/mcp`` request."""

    def __init__(self, app: Any, backend_client: BackendAPIClient) -> None:
        self._app = app
        self._backend_client = backend_client

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        # Allow CORS preflight requests to pass through without auth token.
        if scope.get("method", "").upper() == "OPTIONS":
            await self._app(scope, receive, send)
            return

        raw_token = _parse_bearer(scope.get("headers", []))
        if not raw_token:
            await _send_json_error(
                send,
                401,
                "AUTHENTICATION_REQUIRED",
                "Missing or malformed Authorization Bearer token.",
                www_authenticate=True,
            )
            return

        try:
            await self._backend_client.verify_token(raw_token)
        except BackendAPIError as exc:
            if exc.status_code == 401:
                await _send_json_error(
                    send,
                    401,
                    "INVALID_TOKEN",
                    exc.message,
                    www_authenticate=True,
                )
                return
            await _send_json_error(
                send,
                exc.status_code,
                exc.error_code,
                exc.message,
            )
            return

        with bind_bearer_token(raw_token):
            await self._app(scope, receive, send)
