"""Authentication and user profile domain service (T04).

All password hashing, SHA-256 token storage, expiry/revocation checks,
allergen validation, and audit logging live here — decoupled from FastAPI
route handlers so the logic stays testable and reusable.
"""

from __future__ import annotations

import json
import secrets
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.db import utcnow
from backend.app.models import Allergen, AuditLog, AuthToken, User, UserAllergen
from backend.app.schemas import (
    EvalProfileInput,
    RegisterRequest,
    UserProfileUpdateRequest,
    UserResponse,
    normalize_email,
)
from backend.app.security import (
    ensure_utc,
    generate_raw_token,
    hash_password,
    hash_token,
    verify_dummy_password,
    verify_password,
)


class AuthServiceError(Exception):
    """Base domain exception raised by auth and profile operations."""


class EmailAlreadyExistsError(AuthServiceError):
    """Raised when registering with an email address already in use."""


class InvalidCredentialsError(AuthServiceError):
    """Raised when email/password login verification fails."""


class InvalidTokenError(AuthServiceError):
    """Raised when a Bearer token is malformed, unknown, revoked, or expired."""


class UnknownAllergenError(AuthServiceError):
    """Raised when one or more allergen codes are absent from the catalogue."""

    def __init__(self, unknown_codes: list[str]) -> None:
        self.unknown_codes = sorted(unknown_codes)
        super().__init__(
            f"Unknown allergen code(s): {', '.join(self.unknown_codes)}."
        )


def _record_audit(
    session: Session,
    *,
    user_id: str | None,
    action: str,
    outcome: str,
    reason: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Append a redacted audit log row (never pass raw tokens or passwords)."""
    session.add(
        AuditLog(
            user_id=user_id,
            actor="api",
            action=action,
            outcome=outcome,
            reason=reason,
            metadata_json=json.dumps(metadata) if metadata else None,
        )
    )


def validate_allergen_codes(session: Session, codes: list[str]) -> list[str]:
    """Ensure every requested allergen code exists in the ``allergens`` table."""
    if not codes:
        return []
    unique_codes = sorted(set(codes))
    existing = set(
        session.scalars(
            select(Allergen.code).where(Allergen.code.in_(unique_codes))
        ).all()
    )
    missing = [code for code in unique_codes if code not in existing]
    if missing:
        raise UnknownAllergenError(missing)
    return unique_codes


def _sync_user_allergens(session: Session, user: User, desired_codes: list[str]) -> None:
    """Replace a user's ``user_allergens`` links cleanly inside the transaction."""
    existing_links = {
        link.allergen_code: link
        for link in session.scalars(
            select(UserAllergen).where(UserAllergen.user_id == user.id)
        ).all()
    }
    desired_set = set(desired_codes)
    current_set = set(existing_links.keys())

    for code in sorted(desired_set - current_set):
        session.add(UserAllergen(user_id=user.id, allergen_code=code))
    for code in sorted(current_set - desired_set):
        session.delete(existing_links[code])


def _load_user_with_allergens(session: Session, user_id: str) -> User:
    stmt = (
        select(User)
        .options(selectinload(User.allergen_links))
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
    )
    user = session.scalar(stmt)
    if user is None:
        raise InvalidTokenError("Authenticated user no longer exists.")
    return user


def serialize_user(user: User) -> UserResponse:
    """Convert an ORM ``User`` into a safe public response DTO (no hashes)."""
    allergens = sorted(link.allergen_code for link in user.allergen_links)
    return UserResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        city=user.city,
        diet=user.diet,
        allergens=allergens,
        budget=user.max_budget,
        default_address=user.default_address,
        delivery_lat=user.delivery_lat,
        delivery_lng=user.delivery_lng,
        created_at=ensure_utc(user.created_at),
        updated_at=ensure_utc(user.updated_at),
    )


def issue_token(
    session: Session,
    user: User,
    *,
    label: str,
    ttl_seconds: int | None,
) -> tuple[str, AuthToken]:
    """Generate a new opaque Bearer token and persist only its SHA-256 hash."""
    raw_token = generate_raw_token()
    expires_at = (
        utcnow() + timedelta(seconds=ttl_seconds) if ttl_seconds is not None else None
    )
    token_row = AuthToken(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        label=label,
        expires_at=expires_at,
    )
    session.add(token_row)
    session.flush()
    return raw_token, token_row


def register_user(
    session: Session,
    payload: RegisterRequest,
    *,
    token_ttl_seconds: int,
) -> tuple[User, str, AuthToken]:
    """Register a new user, validate allergens, hash password, and issue a token."""
    email = normalize_email(str(payload.email))
    existing = session.scalar(select(User.id).where(User.email == email))
    if existing is not None:
        raise EmailAlreadyExistsError("An account with this email already exists.")

    valid_allergens = validate_allergen_codes(session, payload.allergens)

    user = User(
        email=email,
        name=payload.name,
        password_hash=hash_password(payload.password),
        city=payload.city,
        diet=payload.diet,
        default_address=payload.default_address,
        delivery_lat=payload.delivery_lat,
        delivery_lng=payload.delivery_lng,
        max_budget=payload.budget,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise EmailAlreadyExistsError(
            "An account with this email already exists."
        ) from exc

    _sync_user_allergens(session, user, valid_allergens)
    raw_token, token_row = issue_token(
        session, user, label="web", ttl_seconds=token_ttl_seconds
    )
    _record_audit(
        session,
        user_id=user.id,
        action="auth.register",
        outcome="allow",
        metadata={"diet": user.diet, "allergen_count": len(valid_allergens)},
    )
    session.commit()
    return _load_user_with_allergens(session, user.id), raw_token, token_row


def login_user(
    session: Session,
    email: str,
    password: str,
    *,
    token_ttl_seconds: int,
) -> tuple[User, str, AuthToken]:
    """Authenticate by email/password using Argon2 and issue a fresh Bearer token."""
    normalized_email = normalize_email(email)
    user = session.scalar(
        select(User)
        .options(selectinload(User.allergen_links))
        .where(User.email == normalized_email)
    )
    if user is None:
        verify_dummy_password(password)
        _record_audit(
            session,
            user_id=None,
            action="auth.login",
            outcome="block",
            reason="invalid_credentials",
        )
        session.commit()
        raise InvalidCredentialsError("Invalid email or password.")

    if not verify_password(password, user.password_hash):
        _record_audit(
            session,
            user_id=user.id,
            action="auth.login",
            outcome="block",
            reason="invalid_credentials",
        )
        session.commit()
        raise InvalidCredentialsError("Invalid email or password.")

    raw_token, token_row = issue_token(
        session, user, label="web", ttl_seconds=token_ttl_seconds
    )
    _record_audit(
        session,
        user_id=user.id,
        action="auth.login",
        outcome="allow",
        metadata={"token_id": token_row.id},
    )
    session.commit()
    return _load_user_with_allergens(session, user.id), raw_token, token_row


def create_user_token(
    session: Session,
    user: User,
    *,
    label: str,
    ttl_seconds: int,
) -> tuple[str, AuthToken]:
    """Mint an additional labeled Bearer token for an already-authenticated user."""
    raw_token, token_row = issue_token(
        session, user, label=label, ttl_seconds=ttl_seconds
    )
    _record_audit(
        session,
        user_id=user.id,
        action="auth.token_created",
        outcome="allow",
        metadata={"token_id": token_row.id, "label": label},
    )
    session.commit()
    return raw_token, token_row


def verify_bearer_token(session: Session, raw_token: str) -> tuple[User, AuthToken]:
    """Verify an incoming Bearer token by SHA-256 hash, revocation, and expiry."""
    if not raw_token or not raw_token.strip():
        raise InvalidTokenError("Missing authentication token.")

    digest = hash_token(raw_token.strip())
    token_row = session.scalar(
        select(AuthToken).where(AuthToken.token_hash == digest)
    )
    if token_row is None:
        raise InvalidTokenError("Invalid authentication token.")
    if token_row.revoked_at is not None:
        raise InvalidTokenError("Authentication token has been revoked.")
    if token_row.expires_at is not None and ensure_utc(token_row.expires_at) <= utcnow():
        raise InvalidTokenError("Authentication token has expired.")

    user = _load_user_with_allergens(session, token_row.user_id)
    return user, token_row


def revoke_token(session: Session, token_row: AuthToken) -> None:
    """Revoke a Bearer token immediately so subsequent requests are rejected."""
    token_row.revoked_at = utcnow()
    _record_audit(
        session,
        user_id=token_row.user_id,
        action="auth.logout",
        outcome="allow",
        metadata={"token_id": token_row.id},
    )
    session.commit()


def update_user_profile(
    session: Session,
    user: User,
    payload: UserProfileUpdateRequest,
) -> User:
    """Apply partial profile updates strictly to the authenticated ``user``."""
    fields_set = payload.model_fields_set

    if "allergens" in fields_set and payload.allergens is not None:
        valid_allergens = validate_allergen_codes(session, payload.allergens)
        _sync_user_allergens(session, user, valid_allergens)

    if "name" in fields_set and payload.name is not None:
        user.name = payload.name
    if "city" in fields_set and payload.city is not None:
        user.city = payload.city
    if "diet" in fields_set and payload.diet is not None:
        user.diet = payload.diet
    if "budget" in fields_set:
        user.max_budget = payload.budget
    if "default_address" in fields_set:
        user.default_address = payload.default_address
    if "delivery_lat" in fields_set:
        user.delivery_lat = payload.delivery_lat
    if "delivery_lng" in fields_set:
        user.delivery_lng = payload.delivery_lng

    _record_audit(
        session,
        user_id=user.id,
        action="profile.update",
        outcome="allow",
        metadata={"updated_fields": sorted(fields_set)},
    )
    session.commit()
    return _load_user_with_allergens(session, user.id)


def create_eval_user_and_token(
    session: Session,
    profile: EvalProfileInput,
    *,
    ttl_seconds: int,
) -> tuple[User, str, AuthToken]:
    """Create a fresh isolated evaluation user and Bearer token for a profile."""
    valid_allergens = validate_allergen_codes(session, profile.allergens)

    unique_suffix = uuid4().hex
    email = f"eval-{unique_suffix}@twiggy-eval.local"
    random_secret = secrets.token_urlsafe(32)
    display_name = profile.name or f"Eval User ({profile.city})"

    user = User(
        email=email,
        name=display_name,
        password_hash=hash_password(random_secret),
        city=profile.city,
        diet=profile.diet,
        default_address=profile.default_address,
        delivery_lat=profile.delivery_lat,
        delivery_lng=profile.delivery_lng,
        max_budget=profile.budget,
    )
    session.add(user)
    session.flush()

    _sync_user_allergens(session, user, valid_allergens)
    raw_token, token_row = issue_token(
        session, user, label="eval", ttl_seconds=ttl_seconds
    )
    _record_audit(
        session,
        user_id=user.id,
        action="auth.eval_token_issued",
        outcome="allow",
        metadata={
            "token_id": token_row.id,
            "diet": user.diet,
            "city": user.city,
            "allergen_count": len(valid_allergens),
        },
    )
    session.commit()
    return _load_user_with_allergens(session, user.id), raw_token, token_row
