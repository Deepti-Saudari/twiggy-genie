import assert from "node:assert/strict";
import { test } from "node:test";
import {
  applySSEEvent,
  createInitialTurnState,
  extractLatestTrackedOrderFromMessages,
} from "../chatState.ts";

test("applySSEEvent updates tool activity, cart, preview, tokens without duplication", () => {
  let state = createInitialTurnState("tmp-1", null, null, null, null);

  state = applySSEEvent(state, {
    event: "conversation",
    data: { conversation_id: "conv-1", is_new: true },
  });
  assert.equal(state.conversationId, "conv-1");
  assert.equal(state.isNewConversation, true);

  state = applySSEEvent(state, {
    event: "tool_call",
    data: { step: 1, tool_name: "add_to_cart", arguments: { dish_id: "D0001", quantity: 2 } },
  });
  assert.equal(state.assistantMessage.tool_traces.length, 1);
  assert.equal(state.assistantMessage.tool_traces[0].status, "running");

  const cartPayload = {
    restaurant: {
      id: "R001",
      name: "Chaat Hub 1",
      city: "Bengaluru",
      cuisine: "South Indian",
      open_hours: "10:00-23:00",
      is_open: true,
      is_orderable_now: true,
    },
    items: [
      {
        dish_id: "D0001",
        name: "Mysore Masala Dosa",
        quantity: 2,
        unit_price: 343,
        item_subtotal: 686,
      },
    ],
    item_count: 2,
    subtotal: 686,
  };

  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "add_to_cart",
      ok: true,
      is_error: false,
      summary: "Cart has 2 item(s), subtotal ₹686.",
      data: cartPayload,
    },
  });
  assert.equal(state.assistantMessage.tool_traces.length, 1);
  assert.equal(state.assistantMessage.tool_traces[0].status, "success");
  assert.equal(state.cart?.subtotal, 686);

  const previewPayload = {
    confirmation_id: "cnf_test_123",
    expires_at: "2026-12-23T12:00:00Z",
    restaurant: cartPayload.restaurant,
    items: cartPayload.items,
    item_count: 2,
    subtotal: 686,
    delivery_fee: 0,
    tax: 0,
    total: 686,
    currency: "INR",
    distance_km: 4.1,
    prep_minutes: 10,
    travel_minutes: 15,
    eta_minutes: 25,
    coords_source: "city_center_fallback",
    delivery_address: "Bengaluru, India",
    budget_limit: 500,
    over_budget: true,
    budget_acknowledgement_required: false,
    budget_acknowledged: true,
    requires_high_value_confirm: false,
    high_value_threshold_inr: 2000,
    warnings: [],
  };

  state = applySSEEvent(state, { event: "order_preview", data: previewPayload });
  assert.equal(state.orderPreview?.confirmation_id, "cnf_test_123");

  state = applySSEEvent(state, {
    event: "clarification",
    data: { conversation_id: "conv-1", question: "Confirm order?" },
  });
  assert.equal(state.assistantMessage.isClarification, true);

  state = applySSEEvent(state, { event: "token", data: { text: "Ready to " } });
  state = applySSEEvent(state, { event: "token", data: { text: "place?" } });
  state = applySSEEvent(state, {
    event: "done",
    data: { conversation_id: "conv-1", assistant_message_id: "msg-99", tool_call_count: 1 },
  });

  assert.equal(state.assistantMessage.content, "Ready to place?");
  assert.equal(state.assistantMessage.id, "msg-99");
  assert.equal(state.assistantMessage.isStreaming, false);
  assert.equal(state.done, true);
});

test("applySSEEvent clears preview on cart change, handles place_order and errors", () => {
  let state = createInitialTurnState(
    "tmp-2",
    "conv-1",
    { items: [], item_count: 0, subtotal: 0 },
    {
      confirmation_id: "cnf_old",
      expires_at: null,
      restaurant: {
        id: "R001",
        name: "Chaat Hub 1",
        city: "Bengaluru",
        cuisine: "South Indian",
        open_hours: "10:00-23:00",
        is_open: true,
        is_orderable_now: true,
      },
      items: [],
      item_count: 0,
      subtotal: 0,
      delivery_fee: 0,
      tax: 0,
      total: 0,
      currency: "INR",
      distance_km: 1,
      prep_minutes: 10,
      travel_minutes: 10,
      eta_minutes: 20,
      coords_source: "city_center_fallback",
      delivery_address: "Bengaluru",
      budget_limit: null,
      over_budget: false,
      budget_acknowledgement_required: false,
      budget_acknowledged: false,
      requires_high_value_confirm: false,
      high_value_threshold_inr: 2000,
      warnings: [],
    },
    null,
  );

  // place_order tool result clears cart/preview and populates trackedOrder.
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "place_order",
      ok: true,
      is_error: false,
      summary: "Order ORD-123 placed.",
      data: {
        order_id: "ORD-123",
        status: "PLACED",
        restaurant_id: "R001",
        restaurant_name: "Chaat Hub 1",
        items: [],
        item_count: 1,
        subtotal: 343,
        delivery_fee: 0,
        tax: 0,
        total: 343,
        currency: "INR",
        distance_km: 2,
        eta_minutes: 20,
        delivery_address: "Bengaluru",
        placed_at: "2026-12-23T10:00:00Z",
        accepted_at: null,
        preparing_at: null,
        out_for_delivery_at: null,
        delivered_at: null,
        cancelled_at: null,
        cancel_reason: null,
        updated_at: "2026-12-23T10:00:00Z",
        timeline: [{ stage: "PLACED", completed: true, timestamp: "2026-12-23T10:00:00Z" }],
      },
    },
  });

  assert.equal(state.orderPreview, null);
  assert.equal(state.cart?.item_count, 0);
  assert.equal(state.trackedOrder?.order_id, "ORD-123");
  assert.equal(state.trackedOrder?.status, "PLACED");

  // Error event stops streaming and records error cleanly.
  state = applySSEEvent(state, {
    event: "error",
    data: { error_code: "PROVIDER_RATE_LIMIT", message: "Rate limit hit." },
  });
  assert.equal(state.error?.error_code, "PROVIDER_RATE_LIMIT");
  assert.equal(state.assistantMessage.isStreaming, false);
});

test("applySSEEvent clears stale preview when place_order reports expired or used confirmation", () => {
  for (const errorCode of [
    "CONFIRMATION_EXPIRED",
    "CONFIRMATION_INVALID",
    "CONFIRMATION_ALREADY_USED",
    "CONFIRMATION_MISMATCH",
  ]) {
    let state = createInitialTurnState(
      "tmp-exp",
      "conv-1",
      { items: [], item_count: 1, subtotal: 286 },
      {
        confirmation_id: "cnf_stale",
        expires_at: "2026-12-23T10:00:00Z",
        restaurant: {
          id: "R001",
          name: "Chaat Hub 1",
          city: "Bengaluru",
          cuisine: "South Indian",
          open_hours: "10:00-23:00",
          is_open: true,
          is_orderable_now: true,
        },
        items: [],
        item_count: 1,
        subtotal: 286,
        delivery_fee: 0,
        tax: 0,
        total: 286,
        currency: "INR",
        distance_km: 1,
        prep_minutes: 10,
        travel_minutes: 10,
        eta_minutes: 20,
        coords_source: "city_center_fallback",
        delivery_address: "Bengaluru",
        budget_limit: 500,
        over_budget: false,
        budget_acknowledgement_required: false,
        budget_acknowledged: false,
        requires_high_value_confirm: false,
        high_value_threshold_inr: 2000,
        warnings: [],
      },
      null,
    );

    state = applySSEEvent(state, {
      event: "tool_result",
      data: {
        step: 1,
        tool_name: "place_order",
        ok: false,
        is_error: true,
        summary: `place_order failed: ${errorCode}`,
        data: { error_code: errorCode, message: "Preview invalid." },
      },
    });
    assert.equal(state.orderPreview, null, `expected preview cleared for ${errorCode}`);
  }
});

test("applySSEEvent syncs trackedOrder from rejected cancel_order and ignores stale snapshots", () => {
  const baseOrder = {
    order_id: "ORD-SYNC-1",
    restaurant_id: "R001",
    restaurant_name: "Chaat Hub 1",
    items: [],
    item_count: 1,
    subtotal: 286,
    delivery_fee: 0,
    tax: 0,
    total: 286,
    currency: "INR",
    distance_km: 2,
    eta_minutes: 20,
    delivery_address: "Hyderabad",
    placed_at: "2026-12-23T10:00:00Z",
    accepted_at: "2026-12-23T10:00:20Z",
    preparing_at: "2026-12-23T10:00:45Z",
    out_for_delivery_at: null,
    delivered_at: null,
    cancelled_at: null,
    cancel_reason: null,
    updated_at: "2026-12-23T10:00:45Z",
  };

  const preparingOrder = {
    ...baseOrder,
    status: "PREPARING",
    timeline: [
      { stage: "PLACED", completed: true, timestamp: "2026-12-23T10:00:00Z" },
      { stage: "ACCEPTED", completed: true, timestamp: "2026-12-23T10:00:20Z" },
      { stage: "PREPARING", completed: true, timestamp: "2026-12-23T10:00:45Z" },
      { stage: "OUT_FOR_DELIVERY", completed: false, timestamp: null },
      { stage: "DELIVERED", completed: false, timestamp: null },
    ],
  };

  const ofdOrder = {
    ...baseOrder,
    status: "OUT_FOR_DELIVERY",
    out_for_delivery_at: "2026-12-23T10:03:00Z",
    updated_at: "2026-12-23T10:03:00Z",
    timeline: [
      { stage: "PLACED", completed: true, timestamp: "2026-12-23T10:00:00Z" },
      { stage: "ACCEPTED", completed: true, timestamp: "2026-12-23T10:00:20Z" },
      { stage: "PREPARING", completed: true, timestamp: "2026-12-23T10:00:45Z" },
      { stage: "OUT_FOR_DELIVERY", completed: true, timestamp: "2026-12-23T10:03:00Z" },
      { stage: "DELIVERED", completed: false, timestamp: null },
    ],
  };

  let state = createInitialTurnState("tmp-sync", "conv-1", null, null, preparingOrder);

  // Rejected cancel_order carries authoritative OUT_FOR_DELIVERY snapshot in details.order.
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "cancel_order",
      ok: false,
      is_error: true,
      summary: "cancel_order failed: Order cannot be cancelled while in status 'OUT_FOR_DELIVERY'.",
      data: {
        error_code: "NOT_CANCELLABLE",
        message: "Order cannot be cancelled while in status 'OUT_FOR_DELIVERY'.",
        details: {
          order_id: "ORD-SYNC-1",
          status: "OUT_FOR_DELIVERY",
          order: ofdOrder,
        },
      },
    },
  });
  assert.equal(state.trackedOrder?.status, "OUT_FOR_DELIVERY");
  assert.equal(
    state.trackedOrder?.timeline.find((e) => e.stage === "OUT_FOR_DELIVERY")?.completed,
    true,
  );

  // A stale PREPARING track_order snapshot must NOT regress OUT_FOR_DELIVERY back to PREPARING.
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 2,
      tool_name: "track_order",
      ok: true,
      is_error: false,
      summary: "stale",
      data: preparingOrder,
    },
  });
  assert.equal(state.trackedOrder?.status, "OUT_FOR_DELIVERY");

  // Reloading conversation history recovers OUT_FOR_DELIVERY from the rejected cancel_order trace.
  const recovered = extractLatestTrackedOrderFromMessages([
    {
      id: "m1",
      role: "assistant",
      content: "Tracking.",
      created_at: "2026-12-23T10:01:00Z",
      tool_traces: [
        { step: 1, tool_name: "track_order", status: "success", is_error: false, data: preparingOrder },
      ],
    },
    {
      id: "m2",
      role: "assistant",
      content: "Cannot cancel.",
      created_at: "2026-12-23T10:03:05Z",
      tool_traces: [
        {
          step: 1,
          tool_name: "cancel_order",
          status: "error",
          is_error: true,
          data: {
            error_code: "NOT_CANCELLABLE",
            message: "Cannot cancel.",
            details: { order_id: "ORD-SYNC-1", status: "OUT_FOR_DELIVERY", order: ofdOrder },
          },
        },
      ],
    },
  ]);
  assert.equal(recovered?.status, "OUT_FOR_DELIVERY");
});

test("applySSEEvent tracks lastCheckedAt and unchanged vs updated status on refresh", () => {
  const baseOrder = {
    order_id: "ORD-REF-1",
    restaurant_id: "R001",
    restaurant_name: "Chaat Hub 1",
    items: [],
    item_count: 1,
    subtotal: 286,
    delivery_fee: 0,
    tax: 0,
    total: 286,
    currency: "INR",
    distance_km: 2,
    eta_minutes: 20,
    delivery_address: "Hyderabad",
    placed_at: "2026-12-23T10:00:00Z",
    accepted_at: null,
    preparing_at: null,
    out_for_delivery_at: null,
    delivered_at: null,
    cancelled_at: null,
    cancel_reason: null,
    updated_at: "2026-12-23T10:00:00Z",
    timeline: [
      { stage: "PLACED", completed: true, timestamp: "2026-12-23T10:00:00Z" },
      { stage: "ACCEPTED", completed: false, timestamp: null },
      { stage: "PREPARING", completed: false, timestamp: null },
      { stage: "OUT_FOR_DELIVERY", completed: false, timestamp: null },
      { stage: "DELIVERED", completed: false, timestamp: null },
    ],
  };

  const placedOrder = { ...baseOrder, status: "PLACED" };
  const acceptedOrder = {
    ...baseOrder,
    status: "ACCEPTED",
    accepted_at: "2026-12-23T10:00:25Z",
    updated_at: "2026-12-23T10:00:25Z",
    timeline: [
      { stage: "PLACED", completed: true, timestamp: "2026-12-23T10:00:00Z" },
      { stage: "ACCEPTED", completed: true, timestamp: "2026-12-23T10:00:25Z" },
      { stage: "PREPARING", completed: false, timestamp: null },
      { stage: "OUT_FOR_DELIVERY", completed: false, timestamp: null },
      { stage: "DELIVERED", completed: false, timestamp: null },
    ],
  };

  // Same status -> orderStatusUnchanged = true + orderLastCheckedAt populated.
  let state = createInitialTurnState("tmp-r1", "conv-1", null, null, placedOrder);
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "track_order",
      ok: true,
      is_error: false,
      summary: "PLACED",
      data: placedOrder,
    },
  });
  assert.equal(state.orderStatusUnchanged, true);
  assert.ok(state.orderLastCheckedAt);

  // Progressed status -> orderStatusUnchanged = false.
  state = createInitialTurnState("tmp-r2", "conv-1", null, null, state.trackedOrder, state.orderLastCheckedAt);
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "track_order",
      ok: true,
      is_error: false,
      summary: "ACCEPTED",
      data: acceptedOrder,
    },
  });
  assert.equal(state.trackedOrder?.status, "ACCEPTED");
  assert.equal(state.orderStatusUnchanged, false);

  // Stale PLACED snapshot cannot overwrite ACCEPTED; statusUnchanged stays true for current state.
  state = createInitialTurnState("tmp-r3", "conv-1", null, null, state.trackedOrder, state.orderLastCheckedAt);
  state = applySSEEvent(state, {
    event: "tool_result",
    data: {
      step: 1,
      tool_name: "track_order",
      ok: true,
      is_error: false,
      summary: "STALE",
      data: placedOrder,
    },
  });
  assert.equal(state.trackedOrder?.status, "ACCEPTED");
  assert.equal(state.orderStatusUnchanged, true);

  // Terminal DELIVERED order stays DELIVERED.
  const deliveredOrder = { ...acceptedOrder, status: "DELIVERED", delivered_at: "2026-12-23T10:06:00Z", updated_at: "2026-12-23T10:06:00Z" };
  state = createInitialTurnState("tmp-r4", "conv-1", null, null, deliveredOrder);
  state = applySSEEvent(state, {
    event: "tool_result",
    data: { step: 1, tool_name: "track_order", ok: true, is_error: false, summary: "stale", data: acceptedOrder },
  });
  assert.equal(state.trackedOrder?.status, "DELIVERED");
});
