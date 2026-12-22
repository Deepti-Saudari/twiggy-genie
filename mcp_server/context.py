"""Per-request caller token context for the Twiggy Genie MCP server (T08).

Uses ``contextvars.ContextVar`` so concurrent async MCP requests belonging to
different users never share or leak Bearer tokens across sessions.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator

_current_bearer_token: ContextVar[str | None] = ContextVar(
    "twiggy_mcp_bearer_token", default=None
)


def get_current_bearer_token() -> str:
    """Return the verified caller Bearer token for the active MCP request."""
    token = _current_bearer_token.get()
    if not token:
        raise RuntimeError("No authenticated caller token is bound to this request.")
    return token


@contextmanager
def bind_bearer_token(raw_token: str) -> Iterator[None]:
    """Bind a caller Bearer token strictly for the duration of one request."""
    reset_token = _current_bearer_token.set(raw_token)
    try:
        yield
    finally:
        _current_bearer_token.reset(reset_token)
