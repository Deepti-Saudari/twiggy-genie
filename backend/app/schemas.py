"""Pydantic v2 request and response schemas for authentication and user profiles."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

# Canonical DB values match User.diet CHECK constraint ('veg','egg','nonveg','jain').
# 'eggetarian' is accepted as an API input alias and normalized to 'egg'.
_DIET_ALIASES: dict[str, str] = {
    "veg": "veg",
    "vegetarian": "veg",
    "jain": "jain",
    "egg": "egg",
    "eggetarian": "egg",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
}

ALLOWED_DIETS_DISPLAY = ("veg", "jain", "eggetarian", "nonveg")


def normalize_diet(value: str) -> str:
    """Validate and normalize a dietary preference string to canonical DB value."""
    if not isinstance(value, str):
        raise ValueError("Diet preference must be a string.")
    cleaned = value.strip().lower()
    canonical = _DIET_ALIASES.get(cleaned)
    if canonical is None:
        raise ValueError(
            f"Unsupported diet {value!r}. Allowed values: {', '.join(ALLOWED_DIETS_DISPLAY)}."
        )
    return canonical


def normalize_allergens(values: list[str]) -> list[str]:
    """Strip, lowercase, validate non-empty, and deduplicate allergen codes."""
    normalized: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Each allergen code must be a non-empty string.")
        normalized.add(item.strip().lower())
    return sorted(normalized)


def normalize_email(value: str) -> str:
    """Canonicalize email addresses for case-insensitive uniqueness and lookup."""
    return value.strip().lower()


def _validate_non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank.")
    return cleaned


class RegisterRequest(BaseModel):
    """Payload to register a new user account with dietary profile."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    city: str = Field(min_length=1, max_length=80)
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = Field(default=None, gt=0)
    default_address: str | None = Field(default=None, max_length=300)
    delivery_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    delivery_lng: float | None = Field(default=None, ge=-180.0, le=180.0)

    @field_validator("name", "city")
    @classmethod
    def check_not_blank(cls, value: str, info) -> str:
        return _validate_non_blank(value, info.field_name)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: EmailStr) -> str:
        return normalize_email(str(value))

    @field_validator("diet")
    @classmethod
    def check_diet(cls, value: str) -> str:
        return normalize_diet(value)

    @field_validator("allergens")
    @classmethod
    def check_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)


class LoginRequest(BaseModel):
    """Payload to authenticate an existing user."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: EmailStr) -> str:
        return normalize_email(str(value))


class TokenCreateRequest(BaseModel):
    """Payload to mint an additional labeled Bearer token for the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="mcp", min_length=1, max_length=40)
    expires_in_seconds: int | None = Field(default=None, gt=0, le=31_536_000)

    @field_validator("label")
    @classmethod
    def check_label(cls, value: str) -> str:
        return _validate_non_blank(value, "label")


class UserProfileUpdateRequest(BaseModel):
    """Partial update payload restricted strictly to the authenticated user's profile.

    ``extra="forbid"`` rejects client-supplied ownership fields such as
    ``id``, ``user_id``, ``email``, or ``password_hash``.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    diet: str | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, gt=0)
    default_address: str | None = Field(default=None, max_length=300)
    delivery_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    delivery_lng: float | None = Field(default=None, ge=-180.0, le=180.0)

    @field_validator("name", "city")
    @classmethod
    def check_optional_not_blank(cls, value: str | None, info) -> str | None:
        if value is None:
            return None
        return _validate_non_blank(value, info.field_name)

    @field_validator("diet")
    @classmethod
    def check_optional_diet(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_diet(value)

    @field_validator("allergens")
    @classmethod
    def check_optional_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_allergens(value)


class UserResponse(BaseModel):
    """Public user profile returned by API endpoints (never exposes hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    city: str
    diet: str
    allergens: list[str]
    budget: int | None
    default_address: str | None
    delivery_lat: float | None
    delivery_lng: float | None
    created_at: datetime
    updated_at: datetime


class AuthTokenResponse(BaseModel):
    """Issued Bearer token response. The raw token is returned only once."""

    token: str
    token_type: Literal["bearer"] = "bearer"
    token_id: str
    label: str
    expires_at: datetime | None
    user: UserResponse


class LogoutResponse(BaseModel):
    """Confirmation returned after revoking the active Bearer token."""

    ok: bool = True
    message: str = "Token revoked."


class EvalProfileInput(BaseModel):
    """Profile specification accepted by ``POST /api/eval/token``."""

    model_config = ConfigDict(extra="forbid")

    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=80)
    budget: int | None = Field(default=None, gt=0)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    default_address: str | None = Field(default=None, max_length=300)
    delivery_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    delivery_lng: float | None = Field(default=None, ge=-180.0, le=180.0)

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str) -> str:
        return _validate_non_blank(value, "city")

    @field_validator("diet")
    @classmethod
    def check_diet(cls, value: str) -> str:
        return normalize_diet(value)

    @field_validator("allergens")
    @classmethod
    def check_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)


class EvalTokenRequest(BaseModel):
    """Request body for ``POST /api/eval/token``.

    Accepts BOTH the official flat contract:
        ``{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [], "city": "...", "budget": 500}``
    and the wrapped form used by earlier callers:
        ``{"profile": {"diet": "...", "allergens": [], "city": "...", "budget": 500}}``

    Rejects mixed payloads (both ``profile`` and flat fields) and unknown keys.
    """

    model_config = ConfigDict(extra="forbid")

    profile: EvalProfileInput | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = None
    name: str | None = None
    default_address: str | None = None
    delivery_lat: float | None = None
    delivery_lng: float | None = None

    @model_validator(mode="after")
    def validate_single_shape(self) -> "EvalTokenRequest":
        flat_fields = (
            self.diet,
            self.allergens,
            self.city,
            self.budget,
            self.name,
            self.default_address,
            self.delivery_lat,
            self.delivery_lng,
        )
        has_flat = any(value is not None for value in flat_fields)
        if self.profile is not None and has_flat:
            raise ValueError(
                "Provide either flat profile fields or nested 'profile', not both."
            )
        if self.profile is None:
            # Validate flat contract strictly through EvalProfileInput.
            flat_payload: dict[str, object] = {}
            if self.diet is not None:
                flat_payload["diet"] = self.diet
            if self.allergens is not None:
                flat_payload["allergens"] = self.allergens
            if self.city is not None:
                flat_payload["city"] = self.city
            if self.budget is not None:
                flat_payload["budget"] = self.budget
            if self.name is not None:
                flat_payload["name"] = self.name
            if self.default_address is not None:
                flat_payload["default_address"] = self.default_address
            if self.delivery_lat is not None:
                flat_payload["delivery_lat"] = self.delivery_lat
            if self.delivery_lng is not None:
                flat_payload["delivery_lng"] = self.delivery_lng
            self.profile = EvalProfileInput.model_validate(flat_payload)
        return self

    def resolve_profile(self) -> EvalProfileInput:
        """Return the validated ``EvalProfileInput`` regardless of request shape."""
        assert self.profile is not None
        return self.profile


class EvalTokenResponse(BaseModel):
    """Response returned by ``POST /api/eval/token`` for automated evaluation."""

    token: str
    token_type: Literal["bearer"] = "bearer"
    token_id: str
    expires_at: datetime | None
    user: UserResponse
