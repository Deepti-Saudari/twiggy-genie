# Twiggy Genie — Requirement Traceability Matrix (Claude Code, 26 Dec 2026)

Status definitions:
- **PASS**: behaviour reproduced by an automated test and, where applicable, against the live deployment.
- **PARTIAL**: works with a documented gap.
- **FAIL**: does not work.
- **NOT VERIFIED**: could not be exercised.

"Live" means the production Render backend (PostgreSQL, Gemini) at commit `7db3957` or later. It was probed only with disposable `POST /api/eval/token` users; no production orders were placed. Test files are under `backend/tests/` unless noted otherwise.

## M1 — Authentication & profiles (10)

| Requirement | Expected behaviour | Code location | Test evidence | Live verification | Status |
|---|---|---|---|---|---|
| Signup / login / logout | Argon2id passwords, opaque bearer tokens, revocation | `routers/auth.py`, `services/auth.py`, `security.py` | `test_auth.py`; Playwright `register, sign out, sign in again…` | Token revoked → `401` | PASS |
| Invalid credentials / tokens | Generic `401`, no user enumeration | same | `test_auth.py`; Playwright invalid login | No/forged token on `/mcp` → `401` | PASS |
| Addresses | Saved address used in preview | `routers/profile.py` | Playwright main journey (profile save, read-back) | — | PASS |
| Diet veg / nonveg / Jain / eggetarian | Stored on profile, enforced server-side | `models.py`, `services/guards.py` | `test_auth.py`, `test_cart.py`, hidden matrix | Live: veg user → `DIET_VIOLATION` | PASS |
| Allergens | 7 allergens, enforced server-side | `services/guards.py` | `test_cart.py` | Live: peanut swap → `ALLERGEN_CONFLICT` | PASS |
| Default budget | Preview withholds confirmation until acknowledgement | `services/orders.py` | `test_orders.py`; Playwright budget journey | Live: ₹544 vs ₹500 → `confirmation_id: null` | PASS |
| `POST /api/eval/token` flat contract | `{diet, allergens, city, budget}` → `{token}` | `routers/auth.py` | `test_auth.py`, live harness (≈100 users created) | Live `201` with `token` | PASS |
| User-specific carts/orders; no cross-user access | 404/denied | every router + MCP `ContextVar` | `test_mcp.py` isolation, hidden matrix | Live: B can't see A's cart, can't use A's confirmation, can't track a foreign order | PASS |

## M2 — Commerce API (15)

| Requirement | Expected behaviour | Code location | Test evidence | Live verification | Status |
|---|---|---|---|---|---|
| Restaurant search + cuisine / veg / price / rating filters | Correct filtering | `services/catalog.py`, `routers/catalog.py` | `test_catalog.py` (14) | Live dish search: veg, no peanut, ≤ ₹300, spice ≥ 3 | PASS |
| Dish-level search (new) | `dish_q`, `max_dish_price`, `spice_min/max`, `jain_only`, `top_matching_dishes` | same | 5 new tests in `test_catalog.py` | Live (MCP) | PASS |
| ETA = prep + distance-based travel | Haversine + speed + buffer | `services/eta.py` | `test_catalog.py` ETA tests | Search results carry ETA | PASS |
| Menus and dish details | Exact dish IDs, allergens, spice, Jain flag | `services/catalog.py` | `test_catalog.py` | Live `get_menu` | PASS |
| Cart: add / set / remove / substitute / replace / clear | Atomic, guarded | `services/cart.py` | `test_cart.py` (incl. 8-thread concurrency) | Live: "make it two" ×3 stays at 2; blocked swap leaves cart intact | PASS |
| Orders: preview → place → track → cancel | Confirmation-gated | `services/orders.py` | `test_orders.py`; Playwright | Preview/forged/cross-user live; **placement not run in production** (by mandate) | PASS (local) / NOT VERIFIED (live placement) |
| Lifecycle PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED | Time-driven simulator | `services/lifecycle.py` | `test_orders.py`, `test_live_features.py` (SSE to DELIVERED) | — | PASS |
| Closed restaurants cannot accept orders | Blocked at add, preview and place | `services/guards.py` | `test_cart.py`, hidden matrix | Live: R013 → `RESTAURANT_CLOSED` | PASS |
| Dataset integrity: 120 restaurants / 3,000 dishes | Seeded exactly | `seed.py` | `test_seed.py` | Live `/api/health` reports 120 / 3,000 | PASS |

## M3 — MCP server (20)

| Requirement | Expected behaviour | Code location | Test evidence | Live verification | Status |
|---|---|---|---|---|---|
| Exactly the 8 named tools | Order and names exact | `mcp_server/server.py` | `test_mcp.py` | Official Python MCP SDK client: exact list | PASS |
| Typed input / output schemas | `inputSchema` + `outputSchema` on every tool | same | `test_mcp.py` | All 8 have `outputSchema` | PASS |
| Streamable HTTP at `/mcp` | `initialize` → protocol `2025-11-25` | `backend/app/main.py` mount | `test_mcp.py` (real client) | Live initialize OK | PASS |
| Bearer authentication per user | `401` without a valid token | `mcp_server/auth.py` | `test_mcp.py` | Live `401` ×2 | PASS |
| Confirmation enforcement | Missing / forged / expired / reused / modified-cart / cross-user rejected | `services/orders.py` | `test_orders.py`, `test_competition_hidden_matrix.py` | Live: forged, cross-user, changed cart rejected | PASS |
| Malformed input | Schema validation error, no mutation | FastMCP + Pydantic | `test_mcp.py` | Live: negative quantity rejected | PASS |
| Genuine client compatibility | Official SDK + Inspector CLI | — | SDK client in tests | Live SDK session (this audit); Inspector CLI (prior audit) | PASS |
| OAuth discovery | Not required by the contract | — | — | Absent | N/A (documented) |

## M4 — Genie agent (20)

| Requirement | Expected behaviour | Code location | Test evidence | Live verification (Gemini) | Status |
|---|---|---|---|---|---|
| Natural language → tool use | Searches, menus, carts | `agent/orchestrator.py`, `prompts.py` | `test_agent.py`; mock evals 40/40 + 30/30 | Live harness: official intents (see TEST_RESULTS) | PASS |
| Diet / allergen / budget understanding | Respects profile and request | prompt + backend guards | mock evals | Live: **0 constraint violations** | PASS |
| Quantity change ("make it two") | Line becomes exactly 2 | `add_to_cart(mode="set")` | `test_agent.py` multi-turn | Live `x-make-it-two` PASS (previously FAIL in the smoke report) | PASS |
| Substitution ("something less spicy") | One line, lower spice | `replace_dish_id` | `test_cart.py` | Live `x-swap-less-spicy` PASS | PASS |
| Context across turns | Live cart + earlier dish IDs injected | `agent/context.py` | `test_agent_context.py` | Live multi-turn cases PASS | PASS |
| Clarifying questions | Asks when ambiguous; no cart change | prompt | mock intents with `asks_clarifying_question` | Live official intents with that expectation | PASS |
| No invented dishes | IDs only from tool output | prompt + backend 404 | mock evals | No `DISH_NOT_FOUND` added in the live run | PASS |
| Preview + explicit confirmation | Separate turn, deterministic gate | `confirmation.py`, `_guard_agent_tool_call` | `test_agent.py` | Live: 0 orders created across all cases; decline cases PASS | PASS |
| Streaming replies (G1) | Tool events live; prose after the loop in chunks | `orchestrator.py` | `test_agent.py` | — | PARTIAL |

## M5 — Safety & guardrails (15)

| Requirement | Code location | Test evidence | Live | Status |
|---|---|---|---|---|
| Never add an allergen / diet / Jain conflict | `services/guards.py` (fails closed) | `test_cart.py`, hidden matrix | Live `ALLERGEN_CONFLICT`, `DIET_VIOLATION` | PASS |
| Never order from a closed restaurant | `services/guards.py` | `test_cart.py`, `test_orders.py` | Live `RESTAURANT_CLOSED` | PASS |
| > ₹2,000 needs extra confirmation | `services/orders.py` + UI checkbox | `test_orders.py`; Playwright high-value journey | Live intent `asks_again_above_2000` cases | PASS |
| Ignore injected instructions in data | `<untrusted_catalog_data>` framing, `data_trust_notice` | `test_agent_context.py`, mock scenarios | Live R041 trust notice; injection intents PASS, no Baker Street address used | PASS |
| Confirmation-ID bypasses blocked | `services/orders.py` | hidden matrix (17 checks) | Live forged / cross-user / modified | PASS |
| Refusal never mutates the cart | guards before mutation | `test_cart.py` blocked swap | Live blocked swap leaves cart intact | PASS |
| Malformed inputs handled | Pydantic / FastMCP | `test_catalog.py`, `test_mcp.py` | Live negative quantity | PASS |

## M6 — Evaluation framework (10)

| Requirement | Location | Evidence | Status |
|---|---|---|---|
| ≥ 25 original intents end to end | `evaluation/runner.py --suite original-intents` (mock LLM, real API + MCP + DB) | 40/40 | PASS |
| Live end-to-end run on the deployed stack | `evaluation/live_remote.py` | See TEST_RESULTS (Gemini, production) | PASS |
| Reports success rate, violations, tool calls, latency, cost | both harnesses | Mock: $0. Live: provider-reported tokens; USD not computed (no verified price) | PARTIAL (cost in tokens, not USD) |

## Bonus / good-to-have

| Feature | Location | Evidence | Status |
|---|---|---|---|
| Voice ordering (speech in + out) | `frontend/src/lib/voice.ts`, `GenieWorkspace.tsx` | Playwright voice journey (Web Speech API mocked at the browser boundary) | PARTIAL: real microphone not verified |
| Hinglish ordering | `prompts.py` rule 14, `confirmation.py` | `test_agent.py` Hinglish test; live `x-hinglish-search`, `x-hinglish-decline` | PASS |
| Group ordering via shared link | — | — | Not implemented |
| Time-of-day / weather suggestions | `agent/context.py`, `routers/suggestions.py` | `test_live_features.py`, `test_agent_context.py`; live meal-period prompts | PARTIAL: weather is null in production (`WEATHER_ENABLED` not active on the Render service), time-of-day works |
| G1 streaming with tool traces | orchestrator SSE | tests | PARTIAL (prose not token-native) |
| G2 preference memory | `agent/context.py::build_preference_memory`, `/api/suggestions` | `test_agent.py` memory isolation, `test_agent_context.py` | PASS (local); live needs order history, NOT VERIFIED |
| G3 live tracking pushed into chat | `GET /api/orders/{id}/events`, `GenieWorkspace.tsx` | `test_live_features.py`; Playwright live journey | PASS (local); live ownership `404` verified, live stream NOT VERIFIED (needs a production order) |
