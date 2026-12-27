"""Deterministic consent check protecting cancel_order in the agent loop.

Cancelling a placed order cannot be undone, so the agent may forward
``cancel_order`` to ``/mcp`` only when the user's *current* message explicitly
authorises it:

- an explicit cancellation request, e.g. "Cancel my order", "Yes, cancel it",
  "order cancel kar do"; or
- a plain yes ("yes", "haan", "go ahead") that answers the assistant's own
  cancellation question in the immediately preceding turn.

Change requests ("I want to change my order"), hedges ("maybe", "should I
cancel?"), negations ("don't cancel"), requests for alternatives and anything
else unclear never authorise cancellation. Like the place_order gate, this runs
in Python after the model decides to call the tool, so the prompt cannot be
talked out of it. It applies to BOTH steps of the server's cancellation handshake
(``request_consent_token=true`` and the call carrying ``cancellation_token``), so an
unclear reply can neither obtain nor spend a token, and a token is only accepted
from the agent if it was issued earlier in the same turn. The Commerce Backend
independently requires that single-use token (bound to user, order and a short
expiry) and enforces ownership and which order states are cancellable.
"""

from __future__ import annotations

import re
from typing import Any, Literal

CancellationConsent = Literal["authorize", "decline", "unclear"]

_CANCEL_VERB_RE = re.compile(r"\bcancel(?:l?ed|l?ing|lation)?\b|रद्द|कैंसिल|कैंसल", re.IGNORECASE)

# Something to cancel, or an imperative marker, next to the verb ("cancel it",
# "cancel my order", "cancel ORD-…", "cancel kar do", "please cancel").
_CANCEL_TARGET_RE = re.compile(
    r"\b(?:it|that|this|order|orders|booking|ord-[a-z0-9]+|please|now|kar\s*do|kardo|karo|kar\s*dijiye|kijiye|kar\s*de)\b"
    r"|कर\s*दो|कर\s*दीजिए|करो",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"\b(?:no|nope|nah|not|never|don'?t|dont|do\s+not|doesn'?t|won'?t|wouldn'?t|shouldn'?t"
    r"|keep\s+(?:it|the\s+order|my\s+order)|mat|nahi|nahin|nai|na|rehne\s+do|rehne\s+dijiye)\b"
    r"|मत|नहीं|ना\b",
    re.IGNORECASE,
)

# Hedges, questions about cancelling, and requests for something else.
_HEDGE_RE = re.compile(
    r"\b(?:maybe|may\s+be|might|perhaps|possibly|probably|not\s+sure|unsure|i\s+think|thinking"
    r"|wonder(?:ing)?|whether|if|should\s+i|can\s+i|could\s+i|is\s+it\s+possible|how\s+(?:do|can|to|would)"
    r"|what\s+if|what\s+happens|later|wait|hold\s+on|hmm+|alternatives?|options?|instead|or"
    r"|shayad|soch\w*|ruko|ruk\s+jao|baad\s+mein|kya)\b"
    r"|शायद|सोच|रुको|बाद\s+में|क्या",
    re.IGNORECASE,
)

# Edits to an order are not a request to cancel the whole order.
_CHANGE_RE = re.compile(
    r"\b(?:change|changing|modify|edit|update|replace|swap|remove|add|item|items|quantity"
    r"|from\s+(?:my|the)\s+order|badal\w*|hata\w*|jod\w*)\b|बदल|हटा",
    re.IGNORECASE,
)

_POLITE_REQUEST_RE = re.compile(r"^(?:please\s+)?(?:can|could|would|will)\s+you\s+(?:please\s+)?cancel\b", re.IGNORECASE)

_BARE_YES_RE = re.compile(
    r"^(?:(?:yes|yeah|yep|yup|sure|ok|okay|please|please\s+do|go\s+ahead|do\s+it|proceed|confirm(?:ed)?"
    r"|haan|haa|han|ha|haanji|ji|haan\s+ji|ji\s+haan|theek\s+hai|thik\s+hai|bilkul|kar\s*do|kar\s*dijiye"
    r"|हाँ|हां|जी|ठीक\s+है|बिल्कुल|कर\s*दो|कर\s*दीजिए)[\s,.!]*)+$",
    re.IGNORECASE,
)

_OFFER_RE = re.compile(r"[^.!?\n]*(?:\bcancel\w*|रद्द|कैंसिल|कैंसल)[^.!?\n]*\?", re.IGNORECASE)

# A question that is not a plain yes/no "shall I cancel?" — an either/or choice
# ("cancel it, or keep it?"), alternatives, or a statement that cancelling is not
# possible ("it can't be cancelled now — want to track it?"). A bare "yes" to such
# a question is ambiguous, so it must not count as an offer to cancel.
_NOT_A_YES_NO_OFFER_RE = re.compile(
    r"\b(?:or|ya|alternatives?|instead|can'?t|cannot|can\s+not|no\s+longer|unable|already)\b|या",
    re.IGNORECASE,
)

_ORDER_ID_RE = re.compile(r"\bORD-[A-Z0-9]+\b", re.IGNORECASE)


def _normalise(message: str) -> str:
    text = (message or "").replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"\s+", " ", text).strip()


def assistant_offered_cancellation(assistant_text: str | None) -> bool:
    """True if the assistant's message asks the user a yes/no question about cancelling."""
    if not assistant_text:
        return False
    text = _normalise(assistant_text)
    return any(
        not _NOT_A_YES_NO_OFFER_RE.search(question.group(0))
        for question in _OFFER_RE.finditer(text)
    )


def classify_cancellation_consent(message: str, *, cancel_offered: bool) -> CancellationConsent:
    """Classify the user's current message as consent to cancel an order.

    ``cancel_offered`` must be True only when the immediately preceding
    assistant message asked whether to cancel.
    """
    text = _normalise(message)
    if not text:
        return "unclear"
    if _NEGATION_RE.search(text):
        return "decline"
    if _HEDGE_RE.search(text) or _CHANGE_RE.search(text):
        return "unclear"
    if text.endswith("?") and not _POLITE_REQUEST_RE.search(text):
        return "unclear"

    if _CANCEL_VERB_RE.search(text):
        if cancel_offered or _CANCEL_TARGET_RE.search(text):
            return "authorize"
        return "unclear"
    if cancel_offered and _BARE_YES_RE.match(text):
        return "authorize"
    return "unclear"


def order_ids_in(text: str | None) -> set[str]:
    return {m.upper() for m in _ORDER_ID_RE.findall(text or "")}


def last_assistant_text(messages: list[Any]) -> str | None:
    """Content of the most recent persisted assistant message, if any."""
    for msg in reversed(messages):
        if getattr(msg, "role", None) == "assistant":
            return str(getattr(msg, "content", "") or "")
    return None


CANCEL_CONSENT_REQUIRED_MESSAGE = (
    "Cancellation was NOT performed and no cancellation token was issued: the user has not "
    "explicitly agreed to cancel. Do not call cancel_order now. Instead: call track_order to check the order's current "
    "status; explain that a placed order cannot be edited, so changing it means cancelling it "
    "(only possible while PLACED, ACCEPTED or PREPARING) and ordering again; then ask exactly: "
    "\"Would you like me to cancel your current order?\" and wait for the user's reply. If the "
    "order can no longer be cancelled, explain why and offer alternatives instead."
)


def guard_cancel_order(
    *,
    arguments: dict[str, Any],
    user_message: str,
    previous_assistant_text: str | None,
    cancelled_this_turn: bool,
    issued_tokens: set[str] | frozenset[str] = frozenset(),
) -> tuple[str, str] | None:
    """Return ``(error_code, message)`` if a cancel_order call must be blocked."""
    if cancelled_this_turn:
        return (
            "DUPLICATE_CANCEL_ORDER",
            "An order was already cancelled during this turn. Do not cancel another one "
            "without a new explicit request from the user.",
        )
    offered = assistant_offered_cancellation(previous_assistant_text)
    consent = classify_cancellation_consent(user_message, cancel_offered=offered)
    if consent == "decline":
        return (
            "CANCELLATION_DECLINED",
            "The user did not ask to cancel (they declined or said not to). Do not cancel the "
            "order; ask how they would like to proceed.",
        )
    if consent != "authorize":
        return ("CANCEL_CONSENT_REQUIRED", CANCEL_CONSENT_REQUIRED_MESSAGE)

    requested = str(arguments.get("order_id") or "").strip().upper()
    named = order_ids_in(user_message) or (order_ids_in(previous_assistant_text) if offered else set())
    if named and requested not in named:
        return (
            "CANCELLATION_ORDER_MISMATCH",
            f"The user agreed to cancel {', '.join(sorted(named))}, not {requested or 'this order'}. "
            "Do not cancel a different order.",
        )

    token = str(arguments.get("cancellation_token") or "").strip()
    if token and token not in issued_tokens:
        return (
            "CANCELLATION_TOKEN_NOT_FROM_THIS_TURN",
            "Use only a cancellation_token obtained in this turn, after the user's explicit "
            "agreement, by calling cancel_order with request_consent_token=true.",
        )
    return None
