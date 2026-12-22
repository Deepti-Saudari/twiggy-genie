"""Security primitives for password hashing, opaque token generation, and hashing.

Kept strictly independent from HTTP routing so authentication logic can be
reused safely by FastAPI routes, tests, and future backend services.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Argon2id with library-recommended memory/time/parallelism defaults.
_PASSWORD_HASHER = PasswordHasher()

# Precomputed dummy hash used when a login email does not exist so response
# timing stays closer to a real Argon2 verification (reduces user enumeration).
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("twiggy-genie-timing-dummy-value")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash without raising."""
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, plain_password))
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Burn comparable Argon2 work when no account matches the login email."""
    verify_password(plain_password, _DUMMY_PASSWORD_HASH)


def generate_raw_token(prefix: str = "twg_") -> str:
    """Generate a cryptographically secure opaque Bearer token (~256 bits entropy)."""
    return f"{prefix}{secrets.token_urlsafe(32)}"


def hash_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest stored in ``auth_tokens.token_hash``."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or offset datetimes to timezone-aware UTC.

    SQLite strips ``tzinfo`` when reading ``DateTime(timezone=True)`` columns
    back, so comparisons against ``utcnow()`` must normalize first.
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
