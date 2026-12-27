"""Provider-independent LLM abstraction supporting Gemini and Groq (T10).

Design goals:
- The agent orchestrator interacts strictly with ``LLMProvider`` — never with
  a vendor SDK directly.
- API keys come exclusively from ``Settings`` (``SecretStr``) and are never
  hardcoded or included in error messages or logs.
- Maps dynamically discovered MCP JSON Schemas into each provider's native
  tool-calling format and parses responses back into normalized ``LLMResponse``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import traceback
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from backend.app.agent.mcp_bridge import DiscoveredMCPTool
from backend.app.agent.prompts import redact_secrets
from backend.app.config import Settings

logger = logging.getLogger(__name__)


class LLMProviderError(Exception):
    """Safe, normalized error raised by any LLM provider adapter."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class LLMToolCall:
    """One normalized tool call requested by an LLM."""

    call_id: str
    name: str
    arguments: dict[str, Any]
    provider_call_id: str | None = None
    thought_signature: bytes | None = None


@dataclass(frozen=True)
class LLMMessage:
    """Provider-neutral conversation turn sent to an LLM."""

    role: str  # "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None


@dataclass(frozen=True)
class LLMResponse:
    """Normalized LLM output containing text and/or tool calls."""

    text: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    needs_clarification: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


def _clean_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip meta-keys that some provider tool validators reject."""
    cleaned: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("$schema", "additionalProperties"):
            continue
        if isinstance(value, dict):
            cleaned[key] = _clean_json_schema(value)
        elif isinstance(value, list):
            cleaned[key] = [
                _clean_json_schema(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            cleaned[key] = value
    if cleaned.get("type") is None and "properties" in cleaned:
        cleaned["type"] = "object"
    return cleaned


def _parse_tool_arguments(raw_args: Any, tool_name: str) -> dict[str, Any]:
    if raw_args is None:
        return {}
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise LLMProviderError(
                "MALFORMED_MODEL_RESPONSE",
                f"Model returned invalid JSON arguments for tool '{tool_name}'.",
            ) from exc
        if not isinstance(parsed, dict):
            raise LLMProviderError(
                "MALFORMED_MODEL_RESPONSE",
                f"Model returned non-object arguments for tool '{tool_name}'.",
            )
        return parsed
    raise LLMProviderError(
        "MALFORMED_MODEL_RESPONSE",
        f"Model returned unsupported argument type for tool '{tool_name}'.",
    )


def _log_provider_exception(
    exc: Exception,
    provider_name: str,
    *,
    model: str | None = None,
) -> None:
    """Log redacted provider exception details and traceback for server diagnostics.

    Never logs API keys, Bearer tokens, database URLs, or prompt contents.
    """
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    safe_msg = redact_secrets(str(exc))
    safe_tb = redact_secrets("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    logger.error(
        "LLM provider failure: provider=%s model=%s status=%s exc_type=%s message=%s\n%s",
        provider_name,
        model or "unknown",
        status_code if status_code is not None else "n/a",
        type(exc).__name__,
        safe_msg,
        safe_tb,
    )


def _classify_provider_exception(
    exc: Exception,
    provider_name: str,
    *,
    model: str | None = None,
) -> LLMProviderError:
    if isinstance(exc, LLMProviderError):
        return exc
    _log_provider_exception(exc, provider_name, model=model)
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return LLMProviderError(
            "PROVIDER_TIMEOUT",
            f"{provider_name} request timed out.",
        )
    text = f"{type(exc).__name__} {exc}".lower()
    if "429" in text or "rate limit" in text or "quota" in text or "resource_exhausted" in text:
        return LLMProviderError(
            "PROVIDER_RATE_LIMIT",
            f"{provider_name} rate limit reached. Please try again shortly.",
        )
    if "timeout" in text or "timed out" in text:
        return LLMProviderError(
            "PROVIDER_TIMEOUT",
            f"{provider_name} request timed out.",
        )
    if (
        "401" in text
        or "403" in text
        or "api key" in text
        or "api_key_invalid" in text
        or "permission_denied" in text
        or "unauthorized" in text
    ):
        return LLMProviderError(
            "PROVIDER_AUTH_ERROR",
            f"{provider_name} rejected the configured API credentials.",
        )
    return LLMProviderError(
        "PROVIDER_ERROR",
        f"{provider_name} encountered an error while generating a response.",
    )


_TRANSIENT_MARKERS = (
    " 500",
    " 502",
    " 503",
    " 504",
    "internal",
    "unavailable",
    "overloaded",
    "server error",
    "try again later",
)
TRANSIENT_RETRY_DELAYS_SECONDS: tuple[float, ...] = (0.8, 2.0)


def _is_transient_provider_exception(exc: Exception) -> bool:
    """True for provider-side 5xx/unavailable failures that are safe to retry.

    Rate limits, timeouts, auth and request (4xx) errors are *not* retried: retrying
    them wastes quota or latency and cannot succeed. A model call has no side
    effects (tools run only after a successful response), so a retry cannot
    duplicate cart or order mutations.
    """
    if isinstance(exc, (LLMProviderError, TimeoutError, asyncio.TimeoutError)):
        return False
    text = f" {type(exc).__name__} {exc}".lower()
    if any(marker in text for marker in ("429", "rate limit", "quota", "resource_exhausted", "401", "403")):
        return False
    return any(marker in text for marker in _TRANSIENT_MARKERS)


async def _call_with_transient_retry(make_call, provider_name: str, *, model: str | None):
    """Run ``make_call()`` (a coroutine factory), retrying transient provider errors."""
    delays = TRANSIENT_RETRY_DELAYS_SECONDS
    for attempt in range(len(delays) + 1):
        try:
            return await make_call()
        except Exception as exc:  # noqa: BLE001 - classified below
            if attempt < len(delays) and _is_transient_provider_exception(exc):
                logger.warning(
                    "%s transient error (attempt %d/%d, model=%s): %s; retrying",
                    provider_name,
                    attempt + 1,
                    len(delays) + 1,
                    model,
                    type(exc).__name__,
                )
                await asyncio.sleep(delays[attempt])
                continue
            raise _classify_provider_exception(exc, provider_name, model=model) from exc
    raise AssertionError("unreachable")  # pragma: no cover


class LLMProvider(ABC):
    """Abstract interface implemented by all supported LLM providers."""

    @abstractmethod
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[DiscoveredMCPTool],
    ) -> LLMResponse:
        """Generate the next assistant text and/or tool calls."""


class GeminiProvider(LLMProvider):
    """Official ``google-genai`` SDK adapter with native function calling."""

    DEFAULT_MODEL = "gemini-3.5-flash-lite"

    def __init__(
        self,
        *,
        api_key: str,
        model: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMProviderError(
                "PROVIDER_MISSING_KEY",
                "GEMINI_API_KEY is required when LLM_PROVIDER=gemini.",
            )
        from google import genai  # Lazy import so tests avoid unnecessary SDK init.

        self._client = genai.Client(api_key=api_key)
        self._model = (model or self.DEFAULT_MODEL).strip()
        self._timeout_seconds = timeout_seconds

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[DiscoveredMCPTool],
    ) -> LLMResponse:
        from google.genai import types

        declarations = [
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description,
                parameters_json_schema=_clean_json_schema(tool.input_schema),
            )
            for tool in tools
        ]
        genai_tools = [types.Tool(function_declarations=declarations)] if declarations else None

        contents: list[types.Content] = []
        provider_id_by_call_id: dict[str, str] = {}
        i = 0
        while i < len(messages):
            msg = messages[i]
            if msg.role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=msg.content)],
                    )
                )
                i += 1
            elif msg.role == "assistant":
                parts: list[types.Part] = []
                if msg.content:
                    parts.append(types.Part.from_text(text=msg.content))
                for call in msg.tool_calls:
                    fc_kwargs: dict[str, Any] = {
                        "name": call.name,
                        "args": call.arguments,
                    }
                    if call.provider_call_id:
                        fc_kwargs["id"] = call.provider_call_id
                        provider_id_by_call_id[call.call_id] = call.provider_call_id
                    part_kwargs: dict[str, Any] = {
                        "function_call": types.FunctionCall(**fc_kwargs),
                    }
                    if call.thought_signature is not None:
                        part_kwargs["thought_signature"] = call.thought_signature
                    parts.append(types.Part(**part_kwargs))
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
                i += 1
            elif msg.role == "tool":
                # Group consecutive tool responses into one user Content turn in exact order.
                tool_parts: list[types.Part] = []
                while i < len(messages) and messages[i].role == "tool":
                    tmsg = messages[i]
                    fr_kwargs: dict[str, Any] = {
                        "name": tmsg.tool_name or "tool",
                        "response": {"result": tmsg.content},
                    }
                    if tmsg.tool_call_id and tmsg.tool_call_id in provider_id_by_call_id:
                        fr_kwargs["id"] = provider_id_by_call_id[tmsg.tool_call_id]
                    tool_parts.append(
                        types.Part(function_response=types.FunctionResponse(**fr_kwargs))
                    )
                    i += 1
                if tool_parts:
                    contents.append(types.Content(role="user", parts=tool_parts))
            else:
                i += 1

        # Gemini 3.x GenerateContent requires requests not end with a trailing model turn.
        while contents and contents[-1].role == "model":
            contents.pop()
        if not contents:
            raise LLMProviderError(
                "MALFORMED_MODEL_RESPONSE",
                "Cannot send a conversation turn without a user or tool message.",
            )

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=genai_tools,
            temperature=0.2,
        )

        response = await _call_with_transient_retry(
            lambda: asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            ),
            "Gemini",
            model=self._model,
        )

        if response is None:
            raise LLMProviderError(
                "MALFORMED_MODEL_RESPONSE",
                "Gemini returned an empty response.",
            )

        text_parts: list[str] = []
        tool_calls: list[LLMToolCall] = []

        candidates = getattr(response, "candidates", None) or []
        if candidates and getattr(candidates[0], "content", None) is not None:
            for part in getattr(candidates[0].content, "parts", None) or []:
                part_text = getattr(part, "text", None)
                if isinstance(part_text, str) and part_text:
                    text_parts.append(part_text)
                fc = getattr(part, "function_call", None)
                if fc is not None and getattr(fc, "name", None):
                    call_args = _parse_tool_arguments(getattr(fc, "args", None), fc.name)
                    raw_id = getattr(fc, "id", None)
                    provider_call_id = str(raw_id) if raw_id else None
                    raw_sig = getattr(part, "thought_signature", None)
                    thought_signature = (
                        raw_sig if isinstance(raw_sig, bytes) else None
                    )
                    tool_calls.append(
                        LLMToolCall(
                            call_id=provider_call_id or f"call_{uuid4().hex[:10]}",
                            name=str(fc.name),
                            arguments=call_args,
                            provider_call_id=provider_call_id,
                            thought_signature=thought_signature,
                        )
                    )
        else:
            fallback_text = getattr(response, "text", None)
            if isinstance(fallback_text, str) and fallback_text:
                text_parts.append(fallback_text)

        usage = getattr(response, "usage_metadata", None)
        in_tok = getattr(usage, "prompt_token_count", None) if usage is not None else None
        out_tok = None
        if usage is not None:
            parts = [
                getattr(usage, "candidates_token_count", None),
                getattr(usage, "thoughts_token_count", None),
            ]
            ints = [p for p in parts if isinstance(p, int)]
            out_tok = sum(ints) if ints else None
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            input_tokens=in_tok if isinstance(in_tok, int) else None,
            output_tokens=out_tok,
        )


class GroqProvider(LLMProvider):
    """Official ``groq`` AsyncGroq SDK adapter with OpenAI-compatible tool calling."""

    DEFAULT_MODEL = "llama-3.3-70b-versatile"

    def __init__(
        self,
        *,
        api_key: str,
        model: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMProviderError(
                "PROVIDER_MISSING_KEY",
                "GROQ_API_KEY is required when LLM_PROVIDER=groq.",
            )
        from groq import AsyncGroq  # Lazy import so tests avoid unnecessary SDK init.

        self._client = AsyncGroq(api_key=api_key, timeout=timeout_seconds)
        self._model = (model or self.DEFAULT_MODEL).strip()
        self._timeout_seconds = timeout_seconds

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[LLMMessage],
        tools: list[DiscoveredMCPTool],
    ) -> LLMResponse:
        groq_messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        for msg in messages:
            if msg.role == "user":
                groq_messages.append({"role": "user", "content": msg.content})
            elif msg.role == "assistant":
                entry: dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.content or None,
                }
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": call.call_id,
                            "type": "function",
                            "function": {
                                "name": call.name,
                                "arguments": json.dumps(call.arguments),
                            },
                        }
                        for call in msg.tool_calls
                    ]
                groq_messages.append(entry)
            elif msg.role == "tool":
                groq_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id or "call_unknown",
                        "content": msg.content,
                    }
                )

        groq_tools = (
            [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": _clean_json_schema(tool.input_schema),
                    },
                }
                for tool in tools
            ]
            if tools
            else None
        )

        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": groq_messages,
            "temperature": 0.2,
        }
        if groq_tools:
            kwargs["tools"] = groq_tools
            kwargs["tool_choice"] = "auto"

        response = await _call_with_transient_retry(
            lambda: asyncio.wait_for(
                self._client.chat.completions.create(**kwargs),
                timeout=self._timeout_seconds,
            ),
            "Groq",
            model=self._model,
        )

        choices = getattr(response, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise LLMProviderError(
                "MALFORMED_MODEL_RESPONSE",
                "Groq returned an empty or malformed response.",
            )

        message = choices[0].message
        text = str(getattr(message, "content", None) or "").strip()
        tool_calls: list[LLMToolCall] = []
        for raw_call in getattr(message, "tool_calls", None) or []:
            fn = getattr(raw_call, "function", None)
            fn_name = getattr(fn, "name", None)
            if not fn_name:
                raise LLMProviderError(
                    "MALFORMED_MODEL_RESPONSE",
                    "Groq returned a tool call without a function name.",
                )
            args = _parse_tool_arguments(getattr(fn, "arguments", None), fn_name)
            tool_calls.append(
                LLMToolCall(
                    call_id=getattr(raw_call, "id", None) or f"call_{uuid4().hex[:10]}",
                    name=str(fn_name),
                    arguments=args,
                )
            )

        usage = getattr(response, "usage", None)
        in_tok = getattr(usage, "prompt_tokens", None) if usage is not None else None
        out_tok = getattr(usage, "completion_tokens", None) if usage is not None else None
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            input_tokens=in_tok if isinstance(in_tok, int) else None,
            output_tokens=out_tok if isinstance(out_tok, int) else None,
        )


_PLACEHOLDER_KEY = re.compile(r"^your_[a-z0-9_]*_here$", re.IGNORECASE)


def _missing_key_reason(secret: str, env_name: str) -> str | None:
    """Why a configured key is unusable (None if it looks usable). Never echoes the key."""
    if not secret.strip():
        return f"{env_name} is not configured."
    if _PLACEHOLDER_KEY.match(secret.strip()):
        return f"{env_name} is still the .env.example placeholder; set a real key in .env."
    return None


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider without exposing API keys."""
    provider = settings.llm_provider
    if provider == "none":
        raise LLMProviderError(
            "PROVIDER_NOT_CONFIGURED",
            "No LLM provider is configured. Set LLM_PROVIDER to 'gemini' or 'groq'.",
        )
    if provider == "gemini":
        secret = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        reason = _missing_key_reason(secret, "GEMINI_API_KEY")
        if reason:
            raise LLMProviderError("PROVIDER_MISSING_KEY", reason)
        return GeminiProvider(
            api_key=secret,
            model=settings.llm_model or None,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if provider == "groq":
        secret = settings.groq_api_key.get_secret_value() if settings.groq_api_key else ""
        reason = _missing_key_reason(secret, "GROQ_API_KEY")
        if reason:
            raise LLMProviderError("PROVIDER_MISSING_KEY", reason)
        return GroqProvider(
            api_key=secret,
            model=settings.llm_model or None,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise LLMProviderError(
        "PROVIDER_NOT_CONFIGURED",
        f"Unsupported LLM provider: {provider!r}. Supported: gemini, groq.",
    )
