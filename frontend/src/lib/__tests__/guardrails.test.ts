import { test } from "node:test";
import assert from "node:assert/strict";
import { countGuardrailChecks, guardrailNotes, shortArgs } from "../guardrails.ts";
import type { ToolTrace } from "../types.ts";

const t = (over: Partial<ToolTrace>): ToolTrace => ({ step: 1, tool_name: "get_menu", status: "success", ...over });

test("menu results with unsafe dishes produce one flagged note", () => {
  const notes = guardrailNotes(
    t({
      data: {
        items: [
          { id: "D1", is_safe_for_user: true, safety_blocks: [] },
          { id: "D2", is_safe_for_user: false, safety_blocks: ["ALLERGEN_CONFLICT:peanut"] },
          { id: "D3", is_safe_for_user: false, safety_blocks: ["DIET_VIOLATION:not_veg"] },
        ],
      },
    }),
  );
  assert.equal(notes.length, 1);
  assert.equal(notes[0].outcome, "flagged");
  assert.match(notes[0].text, /Diet & allergen check: 2 of 3 dishes/);
});

test("all-safe menus and plain tools produce no notes", () => {
  assert.deepEqual(guardrailNotes(t({ data: { items: [{ is_safe_for_user: true }] } })), []);
  assert.deepEqual(guardrailNotes(t({ tool_name: "view_cart", data: { items: [] } })), []);
  assert.deepEqual(guardrailNotes(t({ status: "running", data: { items: [{ is_safe_for_user: false }] } })), []);
});

test("backend block codes become blocked notes; unrelated errors do not", () => {
  const diet = guardrailNotes(
    t({ tool_name: "add_to_cart", is_error: true, status: "error", data: { error_code: "DIET_VIOLATION", message: "Chicken is not veg" } }),
  );
  assert.equal(diet[0].kind, "diet");
  assert.equal(diet[0].outcome, "blocked");
  assert.match(diet[0].text, /Chicken is not veg/);
  const allergen = guardrailNotes(
    t({ tool_name: "add_to_cart", is_error: true, data: { error_code: "ALLERGEN_CONFLICT" } }),
  );
  assert.equal(allergen[0].kind, "allergen");
  assert.deepEqual(guardrailNotes(t({ is_error: true, data: { error_code: "RESTAURANT_CLOSED" } })), []);
});

test("preview budget fields produce a pass or warning note", () => {
  const ok = guardrailNotes(t({ tool_name: "preview_order", data: { total: 286, budget_limit: 500, over_budget: false } }));
  assert.equal(ok[0].outcome, "passed");
  assert.match(ok[0].text, /₹286 is within your ₹500 limit/);
  const over = guardrailNotes(t({ tool_name: "preview_order", data: { total: 2288, budget_limit: 500, over_budget: true } }));
  assert.equal(over[0].outcome, "warning");
  assert.deepEqual(guardrailNotes(t({ tool_name: "preview_order", data: { total: 286, budget_limit: null } })), []);
});

test("countGuardrailChecks sums notes across traces", () => {
  assert.equal(
    countGuardrailChecks([
      t({ data: { items: [{ is_safe_for_user: false, safety_blocks: ["DIET_VIOLATION"] }] } }),
      t({ tool_name: "preview_order", data: { total: 1, budget_limit: 2, over_budget: false } }),
      t({ tool_name: "view_cart", data: {} }),
    ]),
    2,
  );
  assert.equal(countGuardrailChecks([]), 0);
});

test("shortArgs renders compact key=value text and truncates", () => {
  assert.equal(shortArgs({ city: "Hyderabad", diet: "veg", cuisine: null }), "city=Hyderabad, diet=veg");
  assert.equal(shortArgs({ allergens: ["dairy", "egg"] }), "allergens=dairy|egg");
  assert.equal(shortArgs(undefined), "");
  assert.ok(shortArgs({ q: "x".repeat(100) }, 20).endsWith("…"));
  assert.equal(shortArgs({ q: "x".repeat(100) }, 20).length, 20);
});

test("shortArgs masks token-like values", () => {
  assert.equal(
    shortArgs({ confirmation_id: "cnf_abc", cancellation_token: "cxl_xyz", order_id: "ORD-1" }),
    "confirmation_id=•••, cancellation_token=•••, order_id=ORD-1",
  );
});

test("short reasons name the real cause and count dishes", () => {
  const peanut = guardrailNotes(
    t({
      data: {
        items: [
          { is_safe_for_user: false, safety_blocks: ["ALLERGEN_CONFLICT:peanut"] },
          { is_safe_for_user: false, safety_blocks: ["ALLERGEN_CONFLICT:peanut", "DIET_VIOLATION:not_veg"] },
          { is_safe_for_user: true },
        ],
      },
    }),
  );
  assert.equal(peanut[0].short, "Flagged 2 peanut dishes");
  const nonveg = guardrailNotes(t({ data: { items: [{ is_safe_for_user: false, safety_blocks: ["DIET_VIOLATION:not_veg"] }] } }));
  assert.equal(nonveg[0].short, "Flagged 1 non-veg dish");
  const mixed = guardrailNotes(
    t({
      data: {
        items: [
          { is_safe_for_user: false, safety_blocks: ["ALLERGEN_CONFLICT:tree_nut"] },
          { is_safe_for_user: false, safety_blocks: ["DIET_VIOLATION:nonveg"] },
        ],
      },
    }),
  );
  assert.equal(mixed[0].short, "Flagged 2 unsafe dishes");
  assert.equal(
    guardrailNotes(t({ tool_name: "add_to_cart", is_error: true, data: { error_code: "ALLERGEN_CONFLICT" } }))[0].short,
    "Blocked by allergen rule",
  );
});
