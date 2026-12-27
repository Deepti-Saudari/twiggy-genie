// Order-preview lifecycle: a preview is current only while it still describes the cart.
// Regression for "add items -> preview -> clear cart -> search -> old preview still shown".
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  applySSEEvent,
  createInitialTurnState,
  extractLatestPreviewFromMessages,
  findPreviewOwnerId,
  previewMatchesCart,
} from "../chatState.ts";
import type { CartSnapshot, ChatMessage, OrderPreviewPayload } from "../types.ts";

const restaurant = {
  id: "R001",
  name: "Chaat Hub 1",
  city: "Bengaluru",
  cuisine: "South Indian",
  open_hours: "10:00-23:00",
  is_open: true,
  is_orderable_now: true,
};

function cartOf(lines: [string, number][]): CartSnapshot {
  const items = lines.map(([dish_id, quantity]) => ({
    dish_id,
    name: dish_id,
    quantity,
    unit_price: 100,
    item_subtotal: 100 * quantity,
  }));
  return {
    restaurant: lines.length ? restaurant : null,
    items,
    item_count: lines.reduce((n, [, q]) => n + q, 0),
    subtotal: items.reduce((n, i) => n + i.item_subtotal, 0),
  };
}

function previewOf(lines: [string, number][], cid = "cnf_a", overrides: Partial<OrderPreviewPayload> = {}) {
  const cart = cartOf(lines);
  return {
    confirmation_id: cid,
    expires_at: new Date(Date.now() + 300_000).toISOString(),
    restaurant,
    items: cart.items,
    item_count: cart.item_count,
    subtotal: cart.subtotal,
    delivery_fee: 0,
    tax: 0,
    total: cart.subtotal,
    currency: "INR",
    distance_km: 3,
    prep_minutes: 20,
    travel_minutes: 10,
    eta_minutes: 35,
    coords_source: "profile",
    delivery_address: "12 MG Road",
    over_budget: false,
    budget_limit: 500,
    budget_acknowledgement_required: false,
    requires_high_value_confirm: false,
    warnings: [],
    ...overrides,
  } as OrderPreviewPayload;
}

const dosaAndVada: [string, number][] = [
  ["D0001", 1],
  ["D0002", 1],
];

function toolResult(tool_name: string, data: Record<string, unknown>, is_error = false) {
  return { event: "tool_result" as const, data: { step: 1, tool_name, is_error, summary: "", data } };
}

test("previewMatchesCart: only an unexpired preview of exactly the current cart matches", () => {
  const preview = previewOf(dosaAndVada);
  assert.equal(previewMatchesCart(preview, cartOf(dosaAndVada)), true);
  // order of lines does not matter
  assert.equal(previewMatchesCart(preview, cartOf([["D0002", 1], ["D0001", 1]])), true);
  // cleared cart
  assert.equal(previewMatchesCart(preview, cartOf([])), false);
  // quantity changed
  assert.equal(previewMatchesCart(preview, cartOf([["D0001", 2], ["D0002", 1]])), false);
  // a dish removed
  assert.equal(previewMatchesCart(preview, cartOf([["D0001", 1]])), false);
  // expired
  const expired = previewOf(dosaAndVada, "cnf_old", { expires_at: new Date(Date.now() - 1000).toISOString() });
  assert.equal(previewMatchesCart(expired, cartOf(dosaAndVada)), false);
  // nothing to compare
  assert.equal(previewMatchesCart(null, cartOf(dosaAndVada)), false);
  assert.equal(previewMatchesCart(preview, null), false);
});

test("clear cart -> search restaurants: the next turn does not bring the old preview or cart back", () => {
  // State after the user cleared the cart from the panel: empty cart, no preview.
  const empty = cartOf([]);
  let state = createInitialTurnState("tmp", "conv-1", empty, null, null);
  state = applySSEEvent(state, { event: "tool_call", data: { step: 1, tool_name: "search_restaurants", arguments: { q: "paneer" } } });
  state = applySSEEvent(state, toolResult("search_restaurants", { items: [], total: 4 }));
  state = applySSEEvent(state, { event: "done", data: { assistant_message_id: "m2" } });
  assert.equal(state.orderPreview, null);
  assert.deepEqual(state.cart, empty);
});

test("preview -> unrelated task: the preview stops being the current preview", () => {
  const preview = previewOf(dosaAndVada);
  for (const tool of ["search_restaurants", "get_menu", "track_order", "cancel_order"]) {
    let state = createInitialTurnState("tmp", "conv-1", cartOf(dosaAndVada), preview, null);
    state = applySSEEvent(state, toolResult(tool, { ok: true }));
    assert.equal(state.orderPreview, null, `${tool} should retire the preview`);
  }
  // Looking at the cart is part of the same task: the preview stays.
  let state = createInitialTurnState("tmp", "conv-1", cartOf(dosaAndVada), preview, null);
  state = applySSEEvent(state, toolResult("view_cart", cartOf(dosaAndVada) as unknown as Record<string, unknown>));
  assert.equal(state.orderPreview, preview);
  // A failed unrelated tool changes nothing.
  state = applySSEEvent(state, toolResult("search_restaurants", { error_code: "X" }, true));
  assert.equal(state.orderPreview, preview);
});

test("preview -> quantity change: any cart_updated event invalidates the preview", () => {
  const preview = previewOf(dosaAndVada);
  let state = createInitialTurnState("tmp", "conv-1", cartOf(dosaAndVada), preview, null);
  const changed = cartOf([["D0001", 2], ["D0002", 1]]);
  state = applySSEEvent(state, { event: "cart_updated", data: changed as unknown as Record<string, unknown> });
  assert.equal(state.orderPreview, null);
  assert.deepEqual(state.cart, changed);
});

test("new order after clearing / two previews: only the latest preview is current", () => {
  const first = previewOf(dosaAndVada, "cnf_first");
  const second = previewOf([["D0005", 1]], "cnf_second");
  let state = createInitialTurnState("tmp", "conv-1", cartOf(dosaAndVada), first, null);
  state = applySSEEvent(state, { event: "cart_updated", data: cartOf([["D0005", 1]]) as unknown as Record<string, unknown> });
  state = applySSEEvent(state, { event: "order_preview", data: second as unknown as Record<string, unknown> });
  assert.equal(state.orderPreview?.confirmation_id, "cnf_second");
});

test("restoring from history: unrelated or cart-changing tools after a preview retire it", () => {
  const preview = previewOf(dosaAndVada, "cnf_hist");
  const msg = (id: string, tool_name: string, data: Record<string, unknown>): ChatMessage => ({
    id,
    role: "assistant",
    content: "",
    created_at: "2026-12-27T10:00:00Z",
    tool_traces: [{ step: 1, tool_name, status: "success", is_error: false, data }],
  });
  const previewMsg = msg("m1", "preview_order", preview as unknown as Record<string, unknown>);

  assert.equal(extractLatestPreviewFromMessages([previewMsg])?.confirmation_id, "cnf_hist");
  assert.equal(extractLatestPreviewFromMessages([previewMsg, msg("m2", "search_restaurants", { total: 3 })]), null);
  assert.equal(extractLatestPreviewFromMessages([previewMsg, msg("m2", "add_to_cart", { items: [] })]), null);
  // The card belongs to the message that produced it.
  assert.equal(findPreviewOwnerId([previewMsg, msg("m2", "view_cart", { items: [] })]), "m1");
  assert.equal(findPreviewOwnerId([msg("m2", "view_cart", { items: [] })]), null);
});
