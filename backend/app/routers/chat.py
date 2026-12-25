"""Authenticated SSE chat and conversation-history endpoints (T10)."""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.agent.chat_schemas import (
    ChatRequest,
    ConversationDetailResponse,
    ConversationListResponse,
)
from backend.app.agent.orchestrator import (
    ConversationNotFoundError,
    get_conversation_detail,
    list_conversations,
    run_agent_turn,
)
from backend.app.agent.prompts import redact_secrets
from backend.app.agent.providers import LLMProvider
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import (
    AuthContext,
    extract_bearer_token,
    get_auth_context,
    get_current_user,
)
from backend.app.models import User

router = APIRouter(prefix="/api", tags=["agent"])
logger = logging.getLogger(__name__)


def _format_sse(event_name: str, data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event_name}\ndata: {payload}\n\n"


def get_llm_provider_override() -> LLMProvider | None:
    """Dependency hook allowing tests to inject a deterministic mock LLM provider."""
    return None


@router.post("/chat")
async def chat_stream(
    request: Request,
    payload: ChatRequest,
    authorization: str | None = Header(default=None),
    auth: AuthContext = Depends(get_auth_context),
    session: Session = Depends(get_db),
    provider_override: LLMProvider | None = Depends(get_llm_provider_override),
) -> StreamingResponse:
    """Stream Genie AI Agent responses and MCP tool traces via Server-Sent Events."""
    # Caller token is forwarded exclusively to /mcp for this single request.
    raw_token = extract_bearer_token(authorization)
    settings = get_settings()

    async def event_generator() -> AsyncIterator[str]:
        try:
            async for evt in run_agent_turn(
                session=session,
                user=auth.user,
                bearer_token=raw_token,
                message=payload.message,
                conversation_id=payload.conversation_id,
                confirmation_id=payload.confirmation_id,
                track_order_id=payload.track_order_id,
                settings=settings,
                provider=provider_override,
            ):
                if await request.is_disconnected():
                    break
                yield _format_sse(evt["event"], evt["data"])
        except Exception as exc:
            safe_tb = redact_secrets(
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            )
            logger.error(
                "Unhandled SSE stream error: exc_type=%s message=%s\n%s",
                type(exc).__name__,
                redact_secrets(str(exc)),
                safe_tb,
            )
            if not await request.is_disconnected():
                yield _format_sse(
                    "error",
                    {
                        "error_code": "AGENT_INTERNAL_ERROR",
                        "message": "An unexpected error occurred while processing your request.",
                    },
                )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/conversations", response_model=ConversationListResponse)
def get_conversations(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ConversationListResponse:
    """List conversations belonging strictly to the authenticated user."""
    return list_conversations(session, current_user)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
)
def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ConversationDetailResponse:
    """Return full history and tool traces for one caller-owned conversation."""
    try:
        return get_conversation_detail(session, current_user, conversation_id)
    except ConversationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
