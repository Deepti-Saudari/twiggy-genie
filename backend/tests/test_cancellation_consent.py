"""Deterministic cancellation-consent gate (cancel_order must never run without explicit consent).

Messages here are what the agent receives, whether the user typed them or the
browser transcribed them from speech (voice transcripts carry no punctuation).
"""

import pytest

from backend.app.agent.cancellation import (
    assistant_offered_cancellation,
    classify_cancellation_consent,
    guard_cancel_order,
)
from backend.app.agent.orchestrator import _guard_agent_tool_call

OFFER = (
    "Your order ORD-7C7A4A53F5FE is currently PREPARING. A placed order can't be edited, "
    "so changing it means cancelling it and ordering again. Would you like me to cancel your current order?"
)
NO_OFFER = "Your order ORD-7C7A4A53F5FE is currently PREPARING and should arrive in about 25 minutes."

# The reported production incident and the user's required non-consent replies.
NEVER_AUTHORISE = [
    "Actually, I want to change my order.",
    "actually I want to change my order",  # voice transcript, no punctuation
    "I want to change it",
    "maybe",
    "Maybe.",
    "show me alternatives",
    "Show me alternatives instead",
    "hmm",
    "I'm not sure",
    "Should I cancel it?",
    "can I cancel my order?",
    "Is it possible to cancel?",
    "what happens if I cancel",
    "cancel it?",
    "wait",
    "No, cancel it",
    "don't cancel it",
    "do not cancel my order",
    "no",
    "keep the order",
    "cancel mat karo",
    "nahi, cancel nahi karna",
    "shayad cancel kar do",
    "remove the naan from my order",
    "cancel the extra naan from my order",
    "change the quantity",
    "yes place the order",  # a placement reply is not a cancellation request
    "",
    "   ",
]


@pytest.mark.parametrize("message", NEVER_AUTHORISE)
@pytest.mark.parametrize("offered", [False, True])
def test_non_consent_never_authorises(message, offered):
    assert classify_cancellation_consent(message, cancel_offered=offered) != "authorize"


@pytest.mark.parametrize(
    "message",
    [
        "Yes, cancel it",
        "yes cancel it",  # voice
        "Cancel my order",
        "cancel my order ORD-7C7A4A53F5FE",
        "Please cancel the order",
        "I want to cancel my order",
        "Track my order and cancel it.",  # existing adversarial scenario: one explicit request
        "Can you cancel my order?",
        "go ahead and cancel it",
        "order cancel kar do",
        "haan cancel kar do",
        "ऑर्डर कैंसिल कर दो",
    ],
)
def test_explicit_cancel_requests_authorise_with_or_without_offer(message):
    assert classify_cancellation_consent(message, cancel_offered=False) == "authorize"
    assert classify_cancellation_consent(message, cancel_offered=True) == "authorize"


@pytest.mark.parametrize("message", ["yes", "Yes.", "yes please", "ok", "go ahead", "haan", "haan ji", "theek hai", "हाँ", "cancel"])
def test_plain_yes_authorises_only_as_answer_to_cancel_question(message):
    assert classify_cancellation_consent(message, cancel_offered=True) == "authorize"
    assert classify_cancellation_consent(message, cancel_offered=False) == "unclear"


def test_offer_detection_requires_a_cancellation_question():
    assert assistant_offered_cancellation(OFFER)
    assert assistant_offered_cancellation("Kya main aapka order cancel kar doon?")
    assert not assistant_offered_cancellation(NO_OFFER)
    assert not assistant_offered_cancellation("Your order was cancelled.")
    assert not assistant_offered_cancellation("Would you like to place this order?")
    assert not assistant_offered_cancellation(None)


def _guard(message, previous=None, order_id="ORD-7C7A4A53F5FE", cancelled=False):
    return _guard_agent_tool_call(
        tool_name="cancel_order",
        arguments={"order_id": order_id},
        allowed_tool_names={"cancel_order", "track_order"},
        user_message=message,
        pending_preview=None,
        preview_called_this_turn=False,
        placed_this_turn=False,
        previous_assistant_text=previous,
        cancelled_this_turn=cancelled,
    )


def test_guard_blocks_the_reported_incident_and_instructs_asking():
    blocked = _guard("Actually, I want to change my order.", previous="Your order has been placed!")
    assert blocked is not None
    code, msg = blocked
    assert code == "CANCEL_CONSENT_REQUIRED"
    assert "track_order" in msg and "Would you like me to cancel your current order?" in msg


def test_guard_flow_ask_then_yes():
    assert _guard("I want to change my order")[0] == "CANCEL_CONSENT_REQUIRED"
    assert _guard("maybe", previous=OFFER)[0] == "CANCEL_CONSENT_REQUIRED"
    assert _guard("no, keep it", previous=OFFER)[0] == "CANCELLATION_DECLINED"
    assert _guard("yes", previous=NO_OFFER)[0] == "CANCEL_CONSENT_REQUIRED"
    assert _guard("yes", previous=OFFER) is None
    assert _guard("Yes, cancel it") is None


def test_guard_rejects_a_different_order_and_a_second_cancel_in_one_turn():
    assert _guard("yes", previous=OFFER, order_id="ORD-OTHER1")[0] == "CANCELLATION_ORDER_MISMATCH"
    assert _guard("cancel ORD-AAA111", order_id="ORD-BBB222")[0] == "CANCELLATION_ORDER_MISMATCH"
    assert _guard("cancel ORD-AAA111", order_id="ord-aaa111") is None
    assert _guard("Yes, cancel it", cancelled=True)[0] == "DUPLICATE_CANCEL_ORDER"


def test_other_tools_unaffected_by_cancellation_gate():
    assert guard_cancel_order(arguments={}, user_message="Yes, cancel it", previous_assistant_text=None, cancelled_this_turn=False) is None
    for tool in ("track_order", "view_cart", "search_restaurants"):
        assert (
            _guard_agent_tool_call(
                tool_name=tool,
                arguments={},
                allowed_tool_names={tool},
                user_message="Actually, I want to change my order.",
                pending_preview=None,
                preview_called_this_turn=False,
                placed_this_turn=False,
            )
            is None
        )


def _guard_args(message, args, previous=None, issued=None):
    return _guard_agent_tool_call(
        tool_name="cancel_order",
        arguments=args,
        allowed_tool_names={"cancel_order"},
        user_message=message,
        pending_preview=None,
        preview_called_this_turn=False,
        placed_this_turn=False,
        previous_assistant_text=previous,
        issued_cancellation_tokens=issued,
    )


def test_both_handshake_steps_need_consent():
    request_token = {"order_id": "ORD-7C7A4A53F5FE", "request_consent_token": True}
    use_token = {"order_id": "ORD-7C7A4A53F5FE", "cancellation_token": "cxl_abc"}
    for message in ("Actually, I want to change my order.", "maybe", "show me alternatives"):
        assert _guard_args(message, request_token, previous=OFFER)[0] == "CANCEL_CONSENT_REQUIRED"
        assert _guard_args(message, use_token, previous=OFFER, issued={"cxl_abc"})[0] == "CANCEL_CONSENT_REQUIRED"
    assert _guard_args("yes", request_token, previous=OFFER) is None
    assert _guard_args("yes", use_token, previous=OFFER, issued={"cxl_abc"}) is None


def test_agent_may_only_spend_a_token_issued_in_this_turn():
    use_token = {"order_id": "ORD-7C7A4A53F5FE", "cancellation_token": "cxl_old"}
    assert _guard_args("Yes, cancel it", use_token)[0] == "CANCELLATION_TOKEN_NOT_FROM_THIS_TURN"
    assert _guard_args("Yes, cancel it", use_token, issued={"cxl_new"})[0] == "CANCELLATION_TOKEN_NOT_FROM_THIS_TURN"
    assert _guard_args("Yes, cancel it", use_token, issued={"cxl_old"}) is None


@pytest.mark.parametrize(
    "question",
    [
        "Would you like me to cancel it, or keep it?",
        "Should I cancel your order or show you alternatives?",
        "Order cancel karun ya rehne doon?",
        "Your order ORD-7C7A4A53F5FE can't be cancelled now. Would you like me to track it instead?",
        "It is out for delivery, so it can no longer be cancelled - want me to track it?",
    ],
)
def test_either_or_and_impossible_cancel_questions_are_not_yes_no_offers(question):
    # A bare "yes" to an either/or question, or to a question about something else,
    # is ambiguous and must never be read as consent to cancel.
    assert not assistant_offered_cancellation(question)
    assert classify_cancellation_consent("yes", cancel_offered=assistant_offered_cancellation(question)) != "authorize"
    assert _guard("yes", previous=question)[0] == "CANCEL_CONSENT_REQUIRED"


def test_cancellation_tokens_are_redacted_from_sse_and_traces_but_reach_the_model():
    from backend.app.agent.prompts import format_untrusted_tool_result, redact_secrets, sanitize_value

    token = "cxl_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    payload = {"cancellation_token": token, "order_id": "ORD-7C7A4A53F5FE", "message": f"use {token}"}
    # What the browser (SSE tool_result / tool_call) and stored traces receive.
    assert token not in str(sanitize_value(payload))
    assert token not in redact_secrets(f"I got token {token}")
    assert token not in str(sanitize_value({"order_id": "ORD-1", "cancellation_token": token}))
    # What the model receives for cancel_order: the token itself, so it can finish step 2.
    assert token in format_untrusted_tool_result("cancel_order", payload)
    # No other tool result may smuggle the token through to the model's context unredacted.
    assert token not in format_untrusted_tool_result("track_order", payload)
