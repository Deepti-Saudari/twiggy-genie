"""Deterministic confirmation-state checks protecting place_order in the agent loop (T10).

Even if an LLM is tricked by prompt injection or misinterprets a user message,
these checks run inside Python before the agent forwards ``place_order`` to ``/mcp``.
The Commerce Backend independently enforces all confirmation, expiry, snapshot,
budget, high-value, diet, and allergen rules as the final authority.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

_AFFIRMATIVE_RE = re.compile(
    r"^\s*(?:"
    r"yes(?:\b|,|\.|!|\s+please|\s+go\s+ahead|\s+place(?:\s+it|\s+the\s+order)?|\s+confirm(?:\s+it|\s+the\s+order)?|\s+order(?:\s+it)?)?"
    r"|yep(?:\b|,|\.|!)"
    r"|yeah(?:\b|,|\.|!)"
    r"|confirm(?:ed)?(?:\s+the\s+order|\s+order|\s+it|\s+please)?"
    r"|place\s+(?:the\s+)?order(?:\s+please)?"
    r"|go\s+ahead(?:\s+and\s+place(?:\s+the\s+order)?)?"
    r"|proceed(?:\s+with\s+the\s+order)?"
    r"|sure(?:\b|,|\.|!)"
    r"|ok(?:ay)?[,!.]?\s+(?:place|order|confirm|go\s+ahead|proceed)"
    # Hinglish / Hindi (Roman script) affirmatives.
    r"|(?:haan|haa|han|ha|haanji|haan\s+ji|ji\s+haan|ji)(?:\b|,|\.|!)"
    r"|(?:theek|thik|tik)\s+hai"
    r"|bilkul"
    r"|(?:order|place|confirm)\s+kar\s*(?:do|dijiye|de|dena)"
    r"|kar\s*(?:do|dijiye|de)"
    r"|chalega"
    r")\b",
    re.IGNORECASE,
)

_NEGATIVE_OR_CHANGE_RE = re.compile(
    r"\b(no|nope|don'?t|do\s+not|stop|wait|cancel|change|modify|update|remove|add|instead|actually"
    # Hinglish negatives / change requests.
    r"|nahi|nahin|nai|mat|ruko|ruk\s+jao|abhi\s+nahi|badal\w*|hata\w*|cancel\s+kar\w*|aur|jod\w*)\b",
    re.IGNORECASE,
)

_HIGH_VALUE_AFFIRM_RE = re.compile(
    r"\b(2,?000\s+se\s+(?:upar|zyada|jyada)|zyada\s+total|total\s+(?:theek|thik)\s+hai|high[- ]?value|above\s*2,?000|over\s*2,?000|more\s+than\s*2,?000|2,?000\+|large\s+order|yes,?\s+confirm\s+the\s+total|confirm\s+high\s+value|confirm\s+total)\b",
    re.IGNORECASE,
)

_BUDGET_ACK_RE = re.compile(
    r"\b(budget\s+se\s+(?:upar|zyada)\s+(?:theek|thik|chalega)|overage|exceed(?:s|ing)?|over\s+my\s+budget|acknowledge|okay\s+with\s+the\s+higher\s+price|fine\s+to\s+exceed)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PendingPreviewState:
    """Latest usable order preview extracted from prior conversation turns."""

    confirmation_id: str
    total: int
    requires_high_value_confirm: bool
    over_budget: bool
    budget_acknowledgement_required: bool


def classify_user_confirmation(message: str) -> str:
    """Classify a user reply as 'affirm', 'deny_or_modify', or 'ambiguous'."""
    cleaned = message.strip()
    if not cleaned:
        return "ambiguous"
    if _NEGATIVE_OR_CHANGE_RE.search(cleaned):
        return "deny_or_modify"
    if _AFFIRMATIVE_RE.search(cleaned):
        return "affirm"
    return "ambiguous"


def user_explicitly_confirmed_high_value(message: str) -> bool:
    """Return True if the user explicitly acknowledged a high-value (> ₹2,000) order."""
    intent = classify_user_confirmation(message)
    if intent != "affirm":
        return False
    return bool(_HIGH_VALUE_AFFIRM_RE.search(message))


def user_explicitly_acknowledged_budget(message: str) -> bool:
    """Return True if the user acknowledged exceeding their budget limit."""
    cleaned = message.strip()
    if re.search(r"\b(no|nope|don'?t|do\s+not|stop|cancel|nahi|nahin|mat)\b", cleaned, re.IGNORECASE):
        return False
    return bool(_BUDGET_ACK_RE.search(cleaned) or _AFFIRMATIVE_RE.search(cleaned))


def extract_latest_pending_preview(messages: list[Any]) -> PendingPreviewState | None:
    """Scan persisted assistant tool traces (oldest -> newest) for the latest active preview.

    Returns ``None`` if no preview exists, or if a subsequent cart edit / successful
    ``place_order`` invalidated it.
    """
    latest: PendingPreviewState | None = None
    for msg in messages:
        if getattr(msg, "role", None) != "assistant":
            continue
        raw_traces = getattr(msg, "tool_traces_json", None)
        if not raw_traces:
            continue
        try:
            traces = json.loads(raw_traces)
        except (TypeError, ValueError):
            continue
        if not isinstance(traces, list):
            continue
        for entry in traces:
            if not isinstance(entry, dict):
                continue
            tool_name = entry.get("tool_name")
            is_error = bool(entry.get("is_error"))
            data = entry.get("data")
            if is_error or not isinstance(data, dict):
                continue
            if tool_name in ("add_to_cart", "place_order"):
                latest = None
            elif tool_name == "preview_order":
                cid = data.get("confirmation_id")
                if isinstance(cid, str) and cid.strip():
                    latest = PendingPreviewState(
                        confirmation_id=cid.strip(),
                        total=int(data.get("total") or 0),
                        requires_high_value_confirm=bool(
                            data.get("requires_high_value_confirm")
                        ),
                        over_budget=bool(data.get("over_budget")),
                        budget_acknowledgement_required=bool(
                            data.get("budget_acknowledgement_required")
                        ),
                    )
                else:
                    latest = None
    return latest
