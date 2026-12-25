"""Pydantic v2 request and response schemas for chat and conversation endpoints (T10)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ChatRequest(BaseModel):
    """Input payload for ``POST /api/chat`` (SSE streaming)."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    confirmation_id: str | None = Field(default=None, max_length=128)
    track_order_id: str | None = Field(default=None, max_length=64)

    @field_validator("message")
    @classmethod
    def check_message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("message must not be blank.")
        return cleaned

    @field_validator("confirmation_id", "track_order_id")
    @classmethod
    def normalize_optional_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_exclusive_fast_path(self) -> "ChatRequest":
        if self.confirmation_id and self.track_order_id:
            raise ValueError(
                "confirmation_id and track_order_id cannot be supplied together."
            )
        return self


class MessageResponse(BaseModel):
    """Persisted message returned in conversation history endpoints."""

    id: str
    role: str
    content: str
    tool_traces: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    """Summary entry for listing the authenticated user's conversations."""

    id: str
    title: str | None
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    """List of conversations owned by the authenticated user."""

    items: list[ConversationSummaryResponse]
    total: int


class ConversationDetailResponse(BaseModel):
    """Full conversation history belonging strictly to the authenticated user."""

    id: str
    title: str | None
    messages: list[MessageResponse]
    created_at: datetime
    updated_at: datetime
