"""Genie AI Agent orchestrator with MCP-only tool execution and SSE events (T10).

Strict guarantees:
- Calls ONLY the remote ``/mcp`` Streamable HTTP endpoint via ``MCPBridge``
  forwarding the authenticated caller's Bearer token.
- Never imports commerce services (``catalog``, ``cart``, ``orders``, ``guards``);
  every cart/order read or write goes through ``/mcp``. (Read-only preference
  memory is summarised from the caller's own orders in ``agent.context``.)
- Enforces deterministic Python confirmation checks before forwarding
  ``place_order`` or budget-overage acknowledgements to ``/mcp``.
- Persists conversations and redacted tool traces scoped strictly to ``user.id``.
"""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import AsyncIterator, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.agent.chat_schemas import (
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationSummaryResponse,
    MessageResponse,
)
from backend.app.agent.cancellation import guard_cancel_order, last_assistant_text
from backend.app.agent.confirmation import (
    classify_user_confirmation,
    extract_latest_pending_preview,
    user_explicitly_acknowledged_budget,
    user_explicitly_confirmed_high_value,
)
from backend.app.agent.context import (
    TurnContext,
    build_preference_memory,
    compact_cart,
    extract_recent_catalog,
    fetch_weather,
    local_time_context,
    render_context_block,
)
from backend.app.agent.mcp_bridge import MCPBridge, MCPBridgeError, MCPToolResult
from backend.app.agent.prompts import (
    build_system_prompt,
    format_untrusted_tool_result,
    redact_secrets,
    sanitize_value,
)
from backend.app.agent.providers import (
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    build_llm_provider,
)
from backend.app.config import Settings
from backend.app.db import utcnow
from backend.app.models import Conversation, Message, OrderConfirmation, User
from backend.app.security import ensure_utc

logger = logging.getLogger(__name__)


class ConversationNotFoundError(Exception):
    """Raised when a conversation ID is missing or belongs to another user."""


def _make_sse_event(event: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"event": event, "data": sanitize_value(payload)}


def _chunk_text(text: str, chunk_size: int = 80) -> list[str]:
    """Split final response into non-overlapping chunks for clean token streaming."""
    if not text:
        return []
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


def _looks_like_question(text: str) -> bool:
    stripped = text.strip()
    return "?" in stripped


def _get_or_create_conversation(
    session: Session,
    user: User,
    conversation_id: str | None,
    first_message: str,
) -> tuple[Conversation, bool]:
    if conversation_id:
        conv = session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user.id,
            )
        )
        if conv is None:
            raise ConversationNotFoundError(
                f"Conversation {conversation_id!r} not found."
            )
        return conv, False

    title = redact_secrets(first_message.strip())[:80]
    conv = Conversation(user_id=user.id, title=title)
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv, True


def _pending_preview_still_valid(
    session: Session, user: User, preview: Any | None
) -> Any | None:
    """Keep a preview recovered from chat history only if the server still honours it.

    Chat history cannot see cart changes made outside the conversation (the website's
    cart buttons, another conversation, or MCP). Those changes invalidate the preview's
    confirmation in the database, so the database is the source of truth here: a
    stale preview must not reach the system prompt or the confirmation gate.
    """
    if preview is None:
        return None
    row = session.scalar(
        select(OrderConfirmation).where(
            OrderConfirmation.confirmation_id == preview.confirmation_id,
            OrderConfirmation.user_id == user.id,
        )
    )
    # Expiry is left to place_order, which reports it as CONFIRMATION_EXPIRED.
    if row is None or row.status in ("invalidated", "consumed"):
        return None
    return preview


def _load_recent_messages(
    session: Session,
    conversation_id: str,
    limit: int,
) -> list[Message]:
    rows = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def _build_llm_history(
    persisted_messages: list[Message],
    current_user_message: str,
) -> list[LLMMessage]:
    """Reconstruct bounded conversation context for the LLM."""
    history: list[LLMMessage] = []
    for msg in persisted_messages:
        if msg.role in ("user", "assistant"):
            history.append(
                LLMMessage(role=msg.role, content=redact_secrets(msg.content))
            )
    history.append(
        LLMMessage(role="user", content=redact_secrets(current_user_message))
    )
    return history


def _guard_agent_tool_call(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    allowed_tool_names: set[str],
    user_message: str,
    pending_preview,
    preview_called_this_turn: bool,
    placed_this_turn: bool,
    previous_assistant_text: str | None = None,
    cancelled_this_turn: bool = False,
    issued_cancellation_tokens: set[str] | None = None,
) -> tuple[str, str] | None:
    """Return ``(error_code, message)`` if the LLM call must be blocked."""
    if tool_name not in allowed_tool_names:
        return (
            "UNKNOWN_TOOL",
            f"Tool '{tool_name}' is not available on this MCP server.",
        )

    if tool_name == "cancel_order":
        return guard_cancel_order(
            arguments=arguments,
            user_message=user_message,
            previous_assistant_text=previous_assistant_text,
            cancelled_this_turn=cancelled_this_turn,
            issued_tokens=issued_cancellation_tokens or set(),
        )

    if tool_name == "preview_order" and bool(arguments.get("acknowledge_budget_overage")):
        if not user_explicitly_acknowledged_budget(user_message):
            return (
                "BUDGET_ACK_REQUIRED",
                "Cannot set acknowledge_budget_overage=true until the user explicitly "
                "acknowledges exceeding their saved budget.",
            )

    if (
        tool_name == "preview_order"
        and not bool(arguments.get("acknowledge_budget_overage"))
        and pending_preview is not None
        and not preview_called_this_turn
        and classify_user_confirmation(user_message) == "affirm"
    ):
        return (
            "PREVIEW_ALREADY_EXISTS",
            f"A valid order preview already exists from the previous turn "
            f"(confirmation_id={pending_preview.confirmation_id}). "
            "Do NOT call preview_order again — call place_order directly with that confirmation_id "
            "(subject to high-value confirmation rules).",
        )

    if tool_name == "place_order":
        if placed_this_turn:
            return (
                "DUPLICATE_PLACE_ORDER",
                "An order was already placed during this turn. Do not call place_order again.",
            )
        if preview_called_this_turn:
            return (
                "CONFIRMATION_REQUIRED",
                "Cannot call place_order in the same turn as preview_order. Present the "
                "preview and wait for explicit user confirmation in the next turn.",
            )
        if pending_preview is None:
            return (
                "PREVIEW_REQUIRED",
                "No active order preview exists. Call preview_order first and obtain "
                "explicit user confirmation before calling place_order.",
            )

        requested_cid = str(arguments.get("confirmation_id") or "").strip()
        if requested_cid != pending_preview.confirmation_id:
            return (
                "CONFIRMATION_MISMATCH",
                "confirmation_id does not match the latest active preview_order token.",
            )

        user_intent = classify_user_confirmation(user_message)
        if user_intent == "deny_or_modify":
            return (
                "CONFIRMATION_DENIED",
                "The user did not confirm placement (declined or requested a change). "
                "Do not place the order; update the cart or ask how to proceed.",
            )
        if user_intent != "affirm":
            return (
                "CONFIRMATION_AMBIGUOUS",
                "The user's reply is not an explicit confirmation. Ask a clarifying "
                "question before placing the order.",
            )

        if pending_preview.requires_high_value_confirm:
            if not bool(arguments.get("confirm_high_value")):
                return (
                    "HIGH_VALUE_CONFIRM_REQUIRED",
                    f"This order total (₹{pending_preview.total}) exceeds ₹2,000 and "
                    "requires explicit confirm_high_value=true after user confirmation.",
                )
            if not user_explicitly_confirmed_high_value(user_message):
                return (
                    "HIGH_VALUE_CONFIRM_REQUIRED",
                    f"Ask the user to explicitly confirm this high-value order total "
                    f"(₹{pending_preview.total}, above ₹2,000) before calling place_order.",
                )

    return None


async def _build_turn_context(
    *,
    session: Session,
    user: User,
    bridge: MCPBridge,
    allowed_tool_names: set[str],
    recent_history: list[Message],
    settings: Settings,
) -> TurnContext:
    """Gather grounding facts; every piece is optional and failures degrade silently."""
    ctx = TurnContext()
    if "view_cart" in allowed_tool_names:
        try:
            cart_result = await bridge.call_tool("view_cart", {})
            if not cart_result.is_error:
                ctx.cart = compact_cart(cart_result.data)
        except MCPBridgeError:
            ctx.cart = None
    ctx.recent_dishes, ctx.recent_restaurants = extract_recent_catalog(recent_history)
    try:
        ctx.preferences = build_preference_memory(session, user)
    except Exception:  # pragma: no cover - never block a turn on memory
        logger.warning("Preference memory unavailable for this turn.")
        ctx.preferences = None
    ctx.meal_period, ctx.local_time = local_time_context(settings.clock_tz)
    if settings.weather_enabled:
        ctx.weather = await fetch_weather(user.city)
    return ctx


def list_conversations(session: Session, user: User) -> ConversationListResponse:
    """List conversations belonging strictly to the authenticated user."""
    rows = session.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
    ).all()
    items = [
        ConversationSummaryResponse(
            id=row.id,
            title=row.title,
            created_at=ensure_utc(row.created_at),
            updated_at=ensure_utc(row.updated_at),
        )
        for row in rows
    ]
    return ConversationListResponse(items=items, total=len(items))


def get_conversation_detail(
    session: Session,
    user: User,
    conversation_id: str,
) -> ConversationDetailResponse:
    """Return full message history and traces for a caller-owned conversation."""
    conv = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
        )
    )
    if conv is None:
        raise ConversationNotFoundError(
            f"Conversation {conversation_id!r} not found."
        )
    messages = session.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.asc(), Message.id.asc())
    ).all()

    response_messages: list[MessageResponse] = []
    for msg in messages:
        traces: list[dict[str, Any]] = []
        if msg.tool_traces_json:
            try:
                parsed = json.loads(msg.tool_traces_json)
                if isinstance(parsed, list):
                    traces = parsed
            except ValueError:
                traces = []
        response_messages.append(
            MessageResponse(
                id=msg.id,
                role=msg.role,
                content=msg.content,
                tool_traces=traces,
                created_at=ensure_utc(msg.created_at),
            )
        )

    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        messages=response_messages,
        created_at=ensure_utc(conv.created_at),
        updated_at=ensure_utc(conv.updated_at),
    )


async def run_agent_turn(
    *,
    session: Session,
    user: User,
    bearer_token: str,
    message: str,
    conversation_id: str | None,
    settings: Settings,
    confirmation_id: str | None = None,
    track_order_id: str | None = None,
    provider: LLMProvider | None = None,
    mcp_bridge_factory: Callable[[str, str], MCPBridge] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Execute one bounded multi-turn agent step, yielding structured SSE events."""
    try:
        conv, is_new = _get_or_create_conversation(
            session, user, conversation_id, message
        )
    except ConversationNotFoundError as exc:
        yield _make_sse_event(
            "error", {"error_code": "CONVERSATION_NOT_FOUND", "message": str(exc)}
        )
        return

    yield _make_sse_event(
        "conversation", {"conversation_id": conv.id, "is_new": is_new}
    )

    recent_history = _load_recent_messages(
        session, conv.id, limit=settings.agent_max_history_messages
    )
    pending_preview = _pending_preview_still_valid(
        session, user, extract_latest_pending_preview(recent_history)
    )
    previous_assistant_text = last_assistant_text(recent_history)
    llm_messages = _build_llm_history(recent_history, message)

    # Persist the incoming user turn (redacted).
    safe_user_text = redact_secrets(message)
    session.add(
        Message(
            conversation_id=conv.id,
            role="user",
            content=safe_user_text,
        )
    )
    conv.updated_at = utcnow()
    session.commit()

    # Resolve provider cleanly without leaking credentials.
    # Direct button confirmation (confirmation_id) or deterministic Refresh Status
    # (track_order_id) execute strictly through /mcp with the caller's Bearer token,
    # without requiring another LLM round-trip.
    requested_confirmation_id = (confirmation_id or "").strip() or None
    requested_track_order_id = (track_order_id or "").strip() or None
    active_provider = provider
    if (
        active_provider is None
        and requested_confirmation_id is None
        and requested_track_order_id is None
    ):
        try:
            active_provider = build_llm_provider(settings)
        except LLMProviderError as exc:
            yield _make_sse_event(
                "error", {"error_code": exc.error_code, "message": exc.message}
            )
            return

    system_prompt = build_system_prompt(
        user,
        high_value_threshold_inr=settings.high_value_threshold_inr,
        pending_preview=pending_preview,
    )
    bridge_factory = mcp_bridge_factory or (
        lambda url, tok: MCPBridge(
            url,
            tok,
            timeout_seconds=settings.mcp_backend_timeout_seconds,
        )
    )

    tool_traces: list[dict[str, Any]] = []
    usage = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "usage_reported": False}
    preview_called_this_turn = False
    placed_this_turn = False
    cancelled_this_turn = False
    issued_cancellation_tokens: set[str] = set()
    final_text = ""

    try:
        async with bridge_factory(settings.mcp_endpoint_url, bearer_token) as bridge:
            discovered_tools = await bridge.list_tools()
            allowed_tool_names = {tool.name for tool in discovered_tools}

            if requested_track_order_id is not None:
                direct_args = {"order_id": requested_track_order_id}
                safe_args = sanitize_value(direct_args)
                yield _make_sse_event(
                    "tool_call",
                    {"step": 1, "tool_name": "track_order", "arguments": safe_args},
                )
                if "track_order" not in allowed_tool_names:
                    err_msg = "Tool 'track_order' is not available on this MCP server."
                    tool_result = MCPToolResult(
                        tool_name="track_order",
                        is_error=True,
                        data={"error_code": "UNKNOWN_TOOL", "message": err_msg},
                        summary=f"track_order blocked: {err_msg}",
                    )
                    final_text = err_msg
                else:
                    tool_result = await bridge.call_tool("track_order", direct_args)
                    if not tool_result.is_error:
                        oid = str(tool_result.data.get("order_id") or requested_track_order_id)
                        status_val = str(tool_result.data.get("status") or "UNKNOWN")
                        final_text = f"Order {oid} status: {status_val}."
                    else:
                        final_text = str(
                            tool_result.data.get("message")
                            or "Could not retrieve status for that order."
                        )

                trace_entry = {
                    "step": 1,
                    "tool_name": "track_order",
                    "arguments": safe_args,
                    "is_error": tool_result.is_error,
                    "summary": redact_secrets(tool_result.summary),
                    "data": sanitize_value(tool_result.data),
                }
                tool_traces.append(trace_entry)
                yield _make_sse_event(
                    "tool_result",
                    {
                        "step": 1,
                        "tool_name": "track_order",
                        "ok": not tool_result.is_error,
                        "is_error": tool_result.is_error,
                        "summary": trace_entry["summary"],
                        "data": trace_entry["data"],
                    },
                )
            elif requested_confirmation_id is not None:
                direct_args = {
                    "confirmation_id": requested_confirmation_id,
                    "confirm_high_value": bool(
                        pending_preview
                        and pending_preview.requires_high_value_confirm
                        and user_explicitly_confirmed_high_value(message)
                    ),
                }
                safe_args = sanitize_value(direct_args)
                yield _make_sse_event(
                    "tool_call",
                    {"step": 1, "tool_name": "place_order", "arguments": safe_args},
                )
                guard_failure = _guard_agent_tool_call(
                    tool_name="place_order",
                    arguments=direct_args,
                    allowed_tool_names=allowed_tool_names,
                    user_message=message,
                    pending_preview=pending_preview,
                    preview_called_this_turn=preview_called_this_turn,
                    placed_this_turn=placed_this_turn,
                    previous_assistant_text=previous_assistant_text,
                    cancelled_this_turn=cancelled_this_turn,
                    issued_cancellation_tokens=issued_cancellation_tokens,
                )
                if guard_failure is not None:
                    err_code, err_msg = guard_failure
                    tool_result = MCPToolResult(
                        tool_name="place_order",
                        is_error=True,
                        data={"error_code": err_code, "message": err_msg},
                        summary=f"place_order blocked: {err_msg}",
                    )
                    final_text = err_msg
                else:
                    tool_result = await bridge.call_tool("place_order", direct_args)
                    if not tool_result.is_error:
                        placed_this_turn = True
                        pending_preview = None
                        yield _make_sse_event(
                            "cart_updated",
                            {"items": [], "item_count": 0, "subtotal": 0},
                        )
                        order_id = str(tool_result.data.get("order_id") or "")
                        order_status = str(tool_result.data.get("status") or "PLACED")
                        order_total = tool_result.data.get("total")
                        total_text = f" for ₹{order_total}" if order_total is not None else ""
                        final_text = (
                            f"Order {order_id} has been placed{total_text}! "
                            f"Current status: {order_status}."
                        )
                    else:
                        err_code = str(tool_result.data.get("error_code") or "")
                        err_msg = str(
                            tool_result.data.get("message")
                            or "Could not place your order."
                        )
                        if err_code in (
                            "CONFIRMATION_EXPIRED",
                            "CONFIRMATION_INVALID",
                            "CONFIRMATION_ALREADY_USED",
                            "CART_CHANGED",
                        ):
                            pending_preview = None
                            final_text = (
                                f"{err_msg} Please ask me to preview your order again "
                                "to generate a fresh confirmation ID."
                            )
                        else:
                            final_text = err_msg

                trace_entry = {
                    "step": 1,
                    "tool_name": "place_order",
                    "arguments": safe_args,
                    "is_error": tool_result.is_error,
                    "summary": redact_secrets(tool_result.summary),
                    "data": sanitize_value(tool_result.data),
                }
                tool_traces.append(trace_entry)
                yield _make_sse_event(
                    "tool_result",
                    {
                        "step": 1,
                        "tool_name": "place_order",
                        "ok": not tool_result.is_error,
                        "is_error": tool_result.is_error,
                        "summary": trace_entry["summary"],
                        "data": trace_entry["data"],
                    },
                )
            else:
                if settings.agent_context_enabled:
                    turn_ctx = await _build_turn_context(
                        session=session,
                        user=user,
                        bridge=bridge,
                        allowed_tool_names=allowed_tool_names,
                        recent_history=recent_history,
                        settings=settings,
                    )
                    system_prompt = build_system_prompt(
                        user,
                        high_value_threshold_inr=settings.high_value_threshold_inr,
                        pending_preview=pending_preview,
                        context_block=render_context_block(turn_ctx),
                    )
                for step in range(1, settings.agent_max_steps + 1):
                    llm_response = await active_provider.generate(
                        system_prompt=system_prompt,
                        messages=llm_messages,
                        tools=discovered_tools,
                    )
                    usage["llm_calls"] += 1
                    if isinstance(getattr(llm_response, "input_tokens", None), int):
                        usage["input_tokens"] += llm_response.input_tokens
                        usage["usage_reported"] = True
                    if isinstance(getattr(llm_response, "output_tokens", None), int):
                        usage["output_tokens"] += llm_response.output_tokens

                    if not llm_response.tool_calls:
                        final_text = redact_secrets(
                            llm_response.text
                            or "I need a bit more detail to help with your order. What would you like to eat?"
                        )
                        break

                    # Record assistant tool-call message for multi-step provider state.
                    llm_messages.append(
                        LLMMessage(
                            role="assistant",
                            content=llm_response.text,
                            tool_calls=llm_response.tool_calls,
                        )
                    )

                    for call in llm_response.tool_calls:
                        safe_args = sanitize_value(call.arguments)
                        yield _make_sse_event(
                            "tool_call",
                            {
                                "step": step,
                                "tool_name": call.name,
                                "arguments": safe_args,
                            },
                        )

                        guard_failure = _guard_agent_tool_call(
                            tool_name=call.name,
                            arguments=call.arguments,
                            allowed_tool_names=allowed_tool_names,
                            user_message=message,
                            pending_preview=pending_preview,
                            preview_called_this_turn=preview_called_this_turn,
                            placed_this_turn=placed_this_turn,
                            previous_assistant_text=previous_assistant_text,
                            cancelled_this_turn=cancelled_this_turn,
                            issued_cancellation_tokens=issued_cancellation_tokens,
                        )

                        if guard_failure is not None:
                            err_code, err_msg = guard_failure
                            tool_result = MCPToolResult(
                                tool_name=call.name,
                                is_error=True,
                                data={"error_code": err_code, "message": err_msg},
                                summary=f"{call.name} blocked: {err_msg}",
                            )
                        else:
                            tool_result = await bridge.call_tool(call.name, call.arguments)
                            if not tool_result.is_error:
                                if call.name == "preview_order":
                                    preview_called_this_turn = True
                                    pending_preview = None
                                    yield _make_sse_event(
                                        "order_preview", tool_result.data
                                    )
                                elif call.name == "add_to_cart":
                                    pending_preview = None
                                    yield _make_sse_event(
                                        "cart_updated", tool_result.data
                                    )
                                elif call.name == "cancel_order":
                                    issued = tool_result.data.get("cancellation_token")
                                    if isinstance(issued, str) and issued:
                                        issued_cancellation_tokens.add(issued)
                                    if tool_result.data.get("status") == "CANCELLED":
                                        cancelled_this_turn = True
                                elif call.name == "place_order":
                                    placed_this_turn = True
                                    pending_preview = None
                                    yield _make_sse_event(
                                        "cart_updated",
                                        {"items": [], "item_count": 0, "subtotal": 0},
                                    )

                        trace_entry = {
                            "step": step,
                            "tool_name": call.name,
                            "arguments": safe_args,
                            "is_error": tool_result.is_error,
                            "summary": redact_secrets(tool_result.summary),
                            "data": sanitize_value(tool_result.data),
                        }
                        tool_traces.append(trace_entry)

                        yield _make_sse_event(
                            "tool_result",
                            {
                                "step": step,
                                "tool_name": call.name,
                                "ok": not tool_result.is_error,
                                "is_error": tool_result.is_error,
                                "summary": trace_entry["summary"],
                                "data": trace_entry["data"],
                            },
                        )

                        wrapped = format_untrusted_tool_result(
                            call.name,
                            tool_result.data,
                            is_error=tool_result.is_error,
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                content=wrapped,
                                tool_call_id=call.call_id,
                                tool_name=call.name,
                            )
                        )
                else:
                    final_text = (
                        "I reached the maximum number of tool steps for this request. "
                        "Please clarify or narrow down what you'd like to do next."
                    )
    except LLMProviderError as exc:
        logger.warning(
            "Agent turn aborted by LLM provider error: conversation_id=%s error_code=%s",
            conv.id,
            exc.error_code,
        )
        yield _make_sse_event(
            "error", {"error_code": exc.error_code, "message": exc.message}
        )
        return
    except MCPBridgeError as exc:
        logger.warning(
            "Agent turn aborted by MCP bridge error: conversation_id=%s error_code=%s",
            conv.id,
            exc.error_code,
        )
        yield _make_sse_event(
            "error", {"error_code": exc.error_code, "message": exc.message}
        )
        return
    except Exception as exc:
        safe_tb = redact_secrets(
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        )
        logger.error(
            "Unexpected error in agent turn: conversation_id=%s exc_type=%s message=%s\n%s",
            conv.id,
            type(exc).__name__,
            redact_secrets(str(exc)),
            safe_tb,
        )
        yield _make_sse_event(
            "error",
            {
                "error_code": "AGENT_INTERNAL_ERROR",
                "message": "An unexpected error occurred while processing your request.",
            },
        )
        return

    # Persist assistant message and sanitized tool traces.
    assistant_msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content=final_text,
        tool_traces_json=json.dumps(sanitize_value(tool_traces), ensure_ascii=False),
    )
    session.add(assistant_msg)
    conv.updated_at = utcnow()
    session.commit()
    session.refresh(assistant_msg)

    if _looks_like_question(final_text) and not placed_this_turn:
        yield _make_sse_event(
            "clarification",
            {"conversation_id": conv.id, "question": final_text},
        )

    for chunk in _chunk_text(final_text):
        yield _make_sse_event("token", {"text": chunk})

    yield _make_sse_event(
        "done",
        {
            "conversation_id": conv.id,
            "assistant_message_id": assistant_msg.id,
            "tool_call_count": len(tool_traces),
            "usage": usage,
        },
    )
