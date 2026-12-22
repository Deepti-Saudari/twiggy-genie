"""Authenticated user profile endpoints (T04)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.db import get_db
from backend.app.deps import get_current_user
from backend.app.models import User
from backend.app.schemas import UserProfileUpdateRequest, UserResponse
from backend.app.services.auth import (
    UnknownAllergenError,
    serialize_user,
    update_user_profile,
)

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("", response_model=UserResponse)
def get_profile(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the authenticated user's own profile."""
    return serialize_user(current_user)


@router.patch("", response_model=UserResponse)
def patch_profile(
    payload: UserProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> UserResponse:
    """Update only the authenticated user's own profile fields."""
    try:
        updated = update_user_profile(session, current_user, payload)
    except UnknownAllergenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return serialize_user(updated)
