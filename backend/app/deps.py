"""Reusable FastAPI authentication dependencies."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.db import get_db
from backend.app.models import AuthToken, User
from backend.app.services.auth import InvalidTokenError, verify_bearer_token

_BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}


@dataclass(frozen=True)
class AuthContext:
    """Verified caller identity derived strictly from the Bearer token."""

    user: User
    token: AuthToken


def extract_bearer_token(authorization: str | None) -> str:
    """Parse ``Authorization: Bearer <token>`` strictly and reject malformed values."""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
            headers=_BEARER_HEADERS,
        )
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header must use format 'Bearer <token>'.",
            headers=_BEARER_HEADERS,
        )
    return parts[1]


def get_auth_context(
    authorization: str | None = Header(default=None),
    session: Session = Depends(get_db),
) -> AuthContext:
    """Verify the Bearer token and return the authenticated user and token row."""
    raw_token = extract_bearer_token(authorization)
    try:
        user, token_row = verify_bearer_token(session, raw_token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=_BEARER_HEADERS,
        ) from exc
    return AuthContext(user=user, token=token_row)


def get_current_user(auth: AuthContext = Depends(get_auth_context)) -> User:
    """Return the authenticated User instance derived from the Bearer token."""
    return auth.user


def get_optional_current_user(
    authorization: str | None = Header(default=None),
    session: Session = Depends(get_db),
) -> User | None:
    """Return the authenticated User when a Bearer header is supplied, else None.

    If an Authorization header IS provided but malformed, invalid, expired, or
    revoked, fail closed with HTTP 401 rather than silently downgrading to anonymous.
    """
    if authorization is None:
        return None
    raw_token = extract_bearer_token(authorization)
    try:
        user, _ = verify_bearer_token(session, raw_token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=_BEARER_HEADERS,
        ) from exc
    return user
