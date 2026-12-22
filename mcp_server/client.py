"""Reusable async HTTP client used by the MCP server to call the FastAPI backend (T08).

Architectural rule:
- The MCP server NEVER imports SQLAlchemy models, database sessions, or backend
  domain services. Every operation goes through authenticated HTTP calls to the
  existing ``/api/*`` commerce backend, forwarding the caller's Bearer token.
- Non-idempotent requests (especially ``POST /api/orders``) are never retried
  automatically to prevent duplicate orders.
"""

from __future__ import annotations

from typing import Any

import httpx


class BackendAPIError(Exception):
    """Safe, structured error raised when a backend HTTP call fails."""

    def __init__(
        self,
        *,
        status_code: int,
        error_code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.details = details or {}
        super().__init__(message)

    def to_payload(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": self.message,
            "details": self.details,
        }


def _extract_error(response: httpx.Response) -> BackendAPIError:
    """Convert a backend error response into a safe structured error (no token leak)."""
    status_code = response.status_code
    fallback_code = f"HTTP_{status_code}"
    fallback_message = "Backend request failed."

    try:
        body = response.json()
    except ValueError:
        return BackendAPIError(
            status_code=status_code,
            error_code=fallback_code,
            message=fallback_message,
        )

    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        return BackendAPIError(
            status_code=status_code,
            error_code=str(detail.get("error_code") or fallback_code),
            message=str(detail.get("message") or fallback_message),
            details=detail.get("details") if isinstance(detail.get("details"), dict) else {},
        )
    if isinstance(detail, str) and detail.strip():
        return BackendAPIError(
            status_code=status_code,
            error_code=fallback_code,
            message=detail.strip(),
        )
    if isinstance(detail, list) and detail:
        return BackendAPIError(
            status_code=status_code,
            error_code="VALIDATION_ERROR",
            message="One or more request parameters are invalid.",
        )

    return BackendAPIError(
        status_code=status_code,
        error_code=fallback_code,
        message=fallback_message,
    )


class BackendAPIClient:
    """Async HTTP client pooling connections to the Twiggy Commerce Backend."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(
            connect=min(5.0, timeout_seconds),
            read=timeout_seconds,
            write=min(10.0, timeout_seconds),
            pool=min(5.0, timeout_seconds),
        )
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            )
        return self._client

    async def aclose(self) -> None:
        """Close pooled HTTP connections cleanly during shutdown."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        bearer_token: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Issue one authenticated request to the backend with zero implicit retries."""
        headers = {
            "Authorization": f"Bearer {bearer_token}",
            "Accept": "application/json",
        }
        client = self._get_client()
        try:
            response = await client.request(
                method=method,
                url=path,
                headers=headers,
                params=params,
                json=json_body,
            )
        except httpx.TimeoutException as exc:
            raise BackendAPIError(
                status_code=504,
                error_code="BACKEND_TIMEOUT",
                message="The commerce backend timed out while processing the request.",
            ) from exc
        except httpx.RequestError as exc:
            raise BackendAPIError(
                status_code=502,
                error_code="BACKEND_UNAVAILABLE",
                message="The commerce backend could not be reached.",
            ) from exc

        if response.status_code >= 400:
            raise _extract_error(response)

        try:
            data = response.json()
        except ValueError as exc:
            raise BackendAPIError(
                status_code=502,
                error_code="INVALID_BACKEND_RESPONSE",
                message="Received an invalid response from the commerce backend.",
            ) from exc

        if not isinstance(data, dict):
            return {"data": data}
        return data

    async def verify_token(self, bearer_token: str) -> dict[str, Any]:
        """Validate a caller Bearer token via the backend's ``GET /api/auth/me``."""
        return await self.request("GET", "/api/auth/me", bearer_token=bearer_token)
