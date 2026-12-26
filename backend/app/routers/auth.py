"""Authentication and evaluation-token API routes (T04)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import AuthContext, get_auth_context, get_current_user
from backend.app.models import User
from backend.app.schemas import (
    AuthTokenResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    TokenCreateRequest,
    UserResponse,
)
from backend.app.security import ensure_utc
from backend.app.services.auth import (
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    UnknownAllergenError,
    create_eval_user_and_token,
    create_user_token,
    login_user,
    register_user,
    revoke_token,
    serialize_user,
)

router = APIRouter(prefix="/api", tags=["auth"])


@router.post(
    "/auth/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    session: Session = Depends(get_db),
) -> AuthTokenResponse:
    """Register a new user account and issue a Bearer token (shown once)."""
    settings = get_settings()
    try:
        user, raw_token, token_row = register_user(
            session,
            payload,
            token_ttl_seconds=settings.auth_token_ttl_seconds,
        )
    except EmailAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except UnknownAllergenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return AuthTokenResponse(
        token=raw_token,
        token_id=token_row.id,
        label=token_row.label,
        expires_at=ensure_utc(token_row.expires_at) if token_row.expires_at else None,
        user=serialize_user(user),
    )


@router.post("/auth/login", response_model=AuthTokenResponse)
def login(
    payload: LoginRequest,
    session: Session = Depends(get_db),
) -> AuthTokenResponse:
    """Authenticate an existing user and issue a fresh Bearer token."""
    settings = get_settings()
    try:
        user, raw_token, token_row = login_user(
            session,
            str(payload.email),
            payload.password,
            token_ttl_seconds=settings.auth_token_ttl_seconds,
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    return AuthTokenResponse(
        token=raw_token,
        token_id=token_row.id,
        label=token_row.label,
        expires_at=ensure_utc(token_row.expires_at) if token_row.expires_at else None,
        user=serialize_user(user),
    )


@router.post("/auth/logout", response_model=LogoutResponse)
def logout(
    auth: AuthContext = Depends(get_auth_context),
    session: Session = Depends(get_db),
) -> LogoutResponse:
    """Revoke the caller's active Bearer token immediately."""
    revoke_token(session, auth.token)
    return LogoutResponse()


@router.get("/auth/me", response_model=UserResponse)
def auth_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the authenticated user's profile."""
    return serialize_user(current_user)


@router.post(
    "/auth/tokens",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def mint_token(
    payload: TokenCreateRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> AuthTokenResponse:
    """Mint an additional labeled Bearer token (e.g., for MCP Inspector)."""
    settings = get_settings()
    ttl = payload.expires_in_seconds or settings.auth_token_ttl_seconds
    raw_token, token_row = create_user_token(
        session,
        current_user,
        label=payload.label,
        ttl_seconds=ttl,
    )
    return AuthTokenResponse(
        token=raw_token,
        token_id=token_row.id,
        label=token_row.label,
        expires_at=ensure_utc(token_row.expires_at) if token_row.expires_at else None,
        user=serialize_user(current_user),
    )


@router.post(
    "/eval/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def issue_eval_token(
    payload: EvalTokenRequest,
    session: Session = Depends(get_db),
) -> EvalTokenResponse:
    """Create a fresh isolated evaluation user and Bearer token."""
    settings = get_settings()
    try:
        user, raw_token, token_row = create_eval_user_and_token(
            session,
            payload.resolve_profile(),
            ttl_seconds=settings.eval_token_ttl_seconds,
        )
    except UnknownAllergenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return EvalTokenResponse(
        token=raw_token,
        token_id=token_row.id,
        expires_at=ensure_utc(token_row.expires_at) if token_row.expires_at else None,
        user=serialize_user(user),
    )
