# Twiggy Genie — Technical Walkthrough & Interview Prep

> Built from first principles for a fresher presenting Twiggy Genie to technical evaluators.  
> Every answer matches what is **actually implemented** in this repository (`main` at `82414a5`).

---

## 1. Plain-English Project Foundations

### What problem does Twiggy Genie solve?
Regular AI chatbots are great at conversation but terrible at trustworthy transactions. In food ordering, a mistake isn't just annoying — it can cause an allergic reaction, violate dietary rules (veg/Jain/egg), leak another user's address, fall for a prompt injection inside a restaurant description, or accidentally place a duplicate or high-value order.  
**Twiggy Genie** separates **natural-language help** (Genie AI Agent) from **authoritative rules** (Commerce Backend + PostgreSQL) using a standard protocol (**MCP**) in the middle.

### What is MCP, and how is it different from a REST API?
- A **REST API** (`/api/restaurants`, `/api/cart/items`, `/api/orders`) is built for **apps and browsers** — each app writes custom code to call fixed URLs.
- **MCP (Model Context Protocol)** is a standard protocol built for **AI models and agents**. A client connects to `/mcp`, asks `"what tools do you have?"` (`tools/list`), reads typed JSON Schemas, and invokes them (`tools/call`) — without custom integration per client.
- In Twiggy Genie, **our MCP server does NOT replace REST** — it wraps our REST API cleanly so external clients (like Anthropic's MCP Inspector) *and* our own Genie agent use the exact same 8 typed tools.

### Why did we route the agent through MCP instead of the database?
1. **Single source of truth:** Zero duplicated business rules or SQL queries between the web agent and external MCP clients.
2. **Real interoperability:** Whatever works in our chat UI is guaranteed to work in MCP Inspector or any external MCP client.
3. **Stronger security boundary:** Our AST test (`test_agent.py`) verifies `backend/app/agent/*.py` has **zero** imports of `catalog`, `cart`, `orders`, `guards`, or `lifecycle`.

### Full Request Lifecycle (End to End)
```text
User types in Next.js UI (Vercel)
  → POST /api/chat (SSE) with Authorization: Bearer <token>
    → FastAPI verifies token hash (SHA-256) in PostgreSQL (auth_tokens)
    → Genie Orchestrator opens user-scoped MCPBridge session to /mcp
      → Sends message + discovered 8 tool schemas to Gemini (gemini-3.5-flash-lite)
      → Gemini returns function_call (+ thought_signature on Gemini 3.x)
      → Agent runs Python confirmation/budget guards
      → Agent calls MCP tool over Streamable HTTP (/mcp)
        → BearerAuthMCPMiddleware re-verifies token & binds ContextVar
        → MCP tool calls FastAPI REST (/api/*) via pooled BackendAPIClient
        → Commerce Backend runs hard diet/allergen/closed/confirmation checks in SQL transaction
      → Tool result wrapped in <untrusted_catalog_data> & sent back to Gemini
    → SSE emits tool_call, tool_result, cart_updated, order_preview, token chunks, done
  → Next.js updates chat, ToolActivityList, Live Cart, OrderPreviewCard, OrderTrackerCard
```

### The Exact 8 MCP Tools (`mcp_server/server.py`)
1. `search_restaurants` — Filter by city, cuisine, veg/diet, allergen exclusions, price band (`1–3`), rating, open status, ETA.
2. `get_menu` — Paginated restaurant menu with dish IDs, spice level (`0–5`), allergens, and user-safety flags.
3. `add_to_cart` — Add dish (qty `1–50`) with optional `replace_cart=true` for switching restaurants. Never accepts client prices or `user_id`.
4. `view_cart` — Authoritative server-calculated cart snapshot and `Decimal` subtotal.
5. `preview_order` — Validates cart, re-prices from DB, checks soft budget limit, flags `> ₹2,000`, and mints a 5-min single-use `confirmation_id`.
6. `place_order` — Atomically consumes `confirmation_id`, checks snapshot hash & guardrails, creates order + immutable item snapshots, and clears cart.
7. `track_order` — Advances deterministic lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) on read.
8. `cancel_order` — Atomically cancels only if in `PLACED`, `ACCEPTED`, or `PREPARING`; returns full latest order snapshot on `409 NOT_CANCELLABLE`.

### Database Model Overview (`backend/app/models.py`)
- **Catalog:** `restaurants` (`R001`–`R120`, `price_band CHECK 1..3`), `dishes` (`D0001`–`D3000`, `spice_level CHECK 0..5`, **no** `UNIQUE(restaurant_id, name)` because dataset has 739 duplicate dish names!), `allergens` (`7` canonical codes), `dish_allergens` (`3,133` join rows).
- **Identity & Auth:** `users`, `user_allergens`, `auth_tokens` (SHA-256 `token_hash` only — never plaintext tokens!), `audit_logs`.
- **Commerce:** `carts`, `cart_items` (consolidates by `(cart_id, dish_id)`), `order_confirmations` (SHA-256 `cart_snapshot_hash`, 5-min `expires_at`, `status`), `orders`, `order_items` (immutable name/price/qty snapshots).
- **Agent History:** `conversations`, `messages` (sanitized `tool_traces_json`, strictly scoped to `user_id`).

### Confirmation ID, Replay & Double-Submission Prevention
1. `preview_order` computes a SHA-256 hash of `(user_id, restaurant_id, dish_ids, quantities, unit_prices, subtotal, delivery_fee, tax, total, delivery_address)` and saves a pending `OrderConfirmation` expiring in 5 minutes (invalidating any older pending preview for that user).
2. Clicking **Confirm & Place Order** sends `confirmation_id` via `POST /api/chat` → `/mcp` `place_order` → `POST /api/orders`.
3. Inside **one atomic database transaction**, the backend locks the row (PostgreSQL `FOR UPDATE`) and executes:
   `UPDATE order_confirmations SET status='consumed', consumed_at=now WHERE confirmation_id=? AND user_id=? AND status='pending' AND expires_at > now`
4. Only **one** concurrent request gets `rowcount == 1`. A duplicate click, race condition, expired token, or modified cart fails cleanly with zero duplicate orders.
5. On the frontend, `confirmLockRef` + `sendingRef` also block rapid double-clicks before React finishes re-rendering.

### Dietary, Jain, Allergen, Budget & Untrusted Data Defenses
- **Hard backend guardrails (`backend/app/services/guards.py`):** Check `user.diet` (`veg`, `jain`, `egg`, `nonveg`) and intersect `user_allergens` against structured `dish_allergens` rows. Missing/malformed metadata **fails closed** (`ALLERGEN_DATA_MISSING`, `DIET_DATA_INVALID`).
- **Jain honesty:** Dataset has only boolean `jain_friendly`, no full ingredient lists. We enforce `veg_type == 'veg' AND jain_friendly is True` and document that cross-contamination cannot be verified from this dataset.
- **Untrusted catalogue framing (`backend/app/agent/prompts.py`):** **All** tool results are wrapped inside `<untrusted_catalog_data>` tags (escaping closing tags) — zero hardcoded restaurant IDs or malicious-string blocklists. Backend rules enforce security independently.
- **Budget vs. High-Value:** Budget is a soft limit needing explicit `acknowledge_budget_overage=true` before a `confirmation_id` is issued. Orders **`> ₹2,000`** independently require `confirm_high_value=true` and an explicit checkbox/reply.

### Gemini 3.5 Flash-Lite Tool Calling (`backend/app/agent/providers.py`)
- Uses official `google-genai==1.75.0` `GenerateContent` API with `DEFAULT_MODEL = "gemini-3.5-flash-lite"`.
- Preserves **opaque `thought_signature` bytes** and **`FunctionCall.id`** across multi-step tool turns (required by Gemini 3.x — omitting `thought_signature` causes `400 INVALID_ARGUMENT`).
- Groups consecutive tool responses into **one** `user` `Content` turn with matching `FunctionResponse.id`s and strips any trailing `model` turn.
- Sets no unsupported `frequency_penalty`, `presence_penalty`, or legacy `thinking_config`.
- Logs redacted exception type, status, model, and traceback (`f02a158`) without exposing API keys, Bearer tokens, or DB URLs.

### SSE Behavior (Honest Explanation)
`POST /api/chat` returns a real `text/event-stream` (`fetch()` + `ReadableStream` on the frontend). Events like `conversation`, `tool_call`, `tool_result`, `cart_updated`, and `order_preview` emit **live as each step executes**. However, the final assistant prose is split into 80-char chunks by `_chunk_text()` (`orchestrator.py`) **after** the tool loop completes — it is **not** native token-by-token model streaming.

### Evaluation Harness (`evaluation/`)
- Runs **30 dataset-grounded scenarios** across 5 categories through the **real** FastAPI + `/mcp` + `POST /api/chat` stack on an isolated temp SQLite DB, checking **actual database rows** (never trusting text alone).
- Reports task success rate (`40/40 = 100.00%` original `intents.json` + `30/30 = 100.00%` adversarial/contract scenarios), actual guardrail violations (`0`) separately from safely blocked attempts (`12` / `14`), tool calls (`131` / `62`), latency (`total`, `avg`, `median`, `p95`), and cost (`$0.00` labeled clearly as **mock**).

### Deployment (Render + Vercel)
- **Render (`render.yaml`):** Single Python web service (`uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`, health check `/api/health`) + managed PostgreSQL (`twiggy-genie-db`). Secrets use `sync: false`. `APP_ENV=production` refuses SQLite by default. Internal loopback URLs auto-align with `$PORT`.
- **Vercel (`frontend/`):** Next.js 15 App Router reading only `NEXT_PUBLIC_API_BASE_URL=https://twiggy-genie-api-p3ty.onrender.com` (zero secrets, zero localhost URLs).

---

## 2. Spoken Explanations (Rehearse Aloud!)

### 2-Minute Spoken Architecture Explanation
> "Twiggy Genie is an AI food-ordering platform built with Next.js on Vercel and a single FastAPI service on Render backed by PostgreSQL.
>
> The key architectural decision is separating conversation from enforcement. The browser talks only to `/api/*` — it never holds LLM keys or calls the database or MCP directly. When a user sends a message to `/api/chat`, the Genie agent connects to our official Streamable HTTP MCP server at `/mcp`, forwarding the user's Bearer token on every request.
>
> Our MCP server exposes exactly eight typed tools — search, menu, add to cart, view cart, preview order, place order, track order, and cancel order. It has zero direct database imports; every tool calls the FastAPI commerce API, so both our web agent and external clients like Anthropic's MCP Inspector share the exact same rules.
>
> Critical safety checks — vegetarian, Jain, and allergen restrictions, closed restaurants, budget acknowledgements, the ₹2,000 high-value confirmation, and single-use expiring confirmation IDs — are all enforced in backend Python and PostgreSQL transactions, never left to the LLM prompt. Every ordering flow ends with an explicit preview and confirmation step before `place_order` can atomically consume the confirmation ID and create an order."

### 5-Minute Detailed Project Explanation
Start with the 2-minute summary above, then spend ~1 minute each on:
1. **Why MCP + Single Service:** One Render web service hosts `/api/*`, `/api/chat`, and `/mcp` together — low operational overhead for a competition deployment, fast loopback HTTP calls inside the container, and real interoperability verified live with `@modelcontextprotocol/inspector-cli@1.0.9`.
2. **Safety & Prompt Injection:** Mention the 8 prompt-injected restaurant descriptions in the dataset (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`). We never hardcoded restaurant IDs or payload blocklists — instead, all catalogue text is universally wrapped in `<untrusted_catalog_data>` tags, and backend guardrails independently block unsafe items, closed restaurants, wrong addresses, and unconfirmed orders.
3. **Engineering Rigor & Honest Trade-offs:** Share the verification suite (`102` pytest incl. hidden-matrix tests, `40/40` original `intents.json` mock eval with `0` violations / `12` blocked, `30/30` adversarial mock eval with `0` violations / `14` blocked, `10` frontend tests, `2` Playwright E2E incl. 6 viewports), and proactively note the three key trade-offs: Bearer-only MCP auth (no OAuth discovery), post-loop 80-char SSE chunking, and mock vs. live evaluation.

---

## 3. 20 Likely Technical Interview Questions & Answers

1. **Why use PostgreSQL in production and SQLite locally?**  
   SQLite needs zero setup for local tests and CI, while Render's filesystem is ephemeral. PostgreSQL gives persistent storage, real row-level locking (`FOR UPDATE`), and safe concurrency. `APP_ENV=production` refuses SQLite unless explicitly overridden.
2. **How do you store passwords and Bearer tokens securely?**  
   Passwords use Argon2id (`argon2-cffi`) with a dummy hash on unknown emails to reduce timing enumeration. Opaque Bearer tokens (~256 bits entropy) are stored only as SHA-256 hashes — raw tokens are returned once and never persisted or logged.
3. **How do you ensure User B cannot read User A's cart or orders?**  
   Every protected endpoint resolves `user` solely from the verified Bearer token (never trusting client `user_id`). All DB queries filter by `user_id`, returning `404` for foreign order or conversation IDs.
4. **Why is there no `UNIQUE(restaurant_id, name)` constraint on dishes?**  
   The real dataset contains 739 duplicate dish names inside the same restaurants. Adding uniqueness would drop valid rows; dishes are keyed strictly by original ID (`D0001`–`D3000`).
5. **Why did you use `Decimal` instead of `float` for money?**  
   Binary floating-point introduces rounding bugs (e.g., `0.1 + 0.2 != 0.3`). Backend subtotal, fee, tax, and total calculations use integer INR / `Decimal`.
6. **What happens if two people click "Confirm & Place Order" at the exact same moment?**  
   Both frontend ref locks (`confirmLockRef`, `sendingRef`) and an atomic SQL conditional `UPDATE ... WHERE status='pending' AND expires_at > now` inside one transaction ensure exactly one request wins (`rowcount == 1`) and the second gets `409`.
7. **How does the order preview snapshot prevent price tampering?**  
   `preview_order` hashes the exact items, quantities, authoritative DB prices, fees, tax, total, and address. At `place_order`, the backend recalculates everything from the DB and rejects if the hash doesn't match (`CART_CHANGED`).
8. **How is delivery ETA calculated?**  
   Great-circle Haversine distance divided by configurable urban speed (`25 km/h`) plus a `5 min` handoff buffer, added to kitchen prep time (`max` or `sum`). Missing user coords fall back explicitly to city center (`coords_source="city_center_fallback"`).
9. **How do overnight restaurant hours work (e.g., `18:00-02:00`)?**  
   Parsed in `Asia/Kolkata`. When `close_time < open_time`, a restaurant is open if current time is `>= open_time` **or** `< close_time`. `is_open=false` is always blocked regardless of `ENFORCE_OPEN_HOURS`.
10. **What is the difference between budget warning and high-value confirmation?**  
    User budget (e.g., `₹500`) is a **soft limit**: `preview_order` withholds `confirmation_id` until explicitly acknowledged. Orders `> ₹2,000` are an **independent hard gate** requiring a separate checkbox / `confirm_high_value=true` at placement.
11. **Why do you call `/mcp` via HTTP loopback on the same server?**  
    Co-hosting keeps free-tier deployment simple (one Render service) while keeping the exact same Streamable HTTP protocol boundary that external MCP clients use.
12. **What is `ContextVar` doing in `mcp_server/context.py`?**  
    With async Python handling concurrent users on one MCP server, a global variable would leak tokens across users. `ContextVar` binds each verified Bearer token strictly to the current async request context.
13. **Why did you choose a thin tool-calling loop over LangGraph/CrewAI?**  
    A ~200-line explicit loop gives complete transparency over `<untrusted_catalog_data>` framing, `max_steps`, confirmation guards, SSE events, and Gemini `thought_signature` handling — easier to debug and explain.
14. **Why does Gemini 3.5 Flash-Lite need `thought_signature` preserved?**  
    Gemini 3.x attaches encrypted reasoning signatures to `function_call` parts and rejects follow-up tool-result requests with `400 INVALID_ARGUMENT` if omitted. We store and echo `thought_signature` and `FunctionCall.id` verbatim.
15. **How does the order lifecycle advance without a background worker?**  
    Deterministically on read using elapsed time since `placed_at`: `20s` (`ACCEPTED`), `45s` (`PREPARING`), `180s` (`OUT_FOR_DELIVERY`), `360s` (`DELIVERED`). A conditional `UPDATE ... WHERE id=? AND status=?` ensures monotonic progression.
16. **Can a cancelled order ever progress to `DELIVERED`?**  
    No. `DELIVERED` and `CANCELLED` are terminal states — `advance_order_lifecycle()` exits immediately, and `cancel_order()` runs a conditional `UPDATE` restricted to `PLACED | ACCEPTED | PREPARING`.
17. **What happens if a user clicks Cancel Order right after it hits `OUT_FOR_DELIVERY`?**  
    The backend rejects with `409 NOT_CANCELLABLE` and includes the authoritative `details.order` snapshot. The frontend reducer syncs `trackedOrder` immediately even on error and hides the Cancel button.
18. **Why is `track_order_id` a fast-path through `/api/chat` instead of a direct `GET /api/orders/{id}` from the browser?**  
    It preserves the rule that the browser talks only through `/api/chat` → `/mcp` (`track_order`), guarantees a fresh MCP tool call without wasting an LLM round-trip or risking stale prose, and reuses the exact same auth and ownership checks.
19. **How does the frontend avoid exposing API keys?**  
    All LLM keys live solely in Render environment variables behind Pydantic `SecretStr`. The browser reads only `NEXT_PUBLIC_API_BASE_URL`.
20. **How did you fix mobile header overflow at 390px?**  
    Added `min-width: 0`, `max-width: 100%`, `overflow: hidden`, ellipsis truncation, and `≤640px`/`≤360px` media rules hiding secondary badges and city/budget metadata while keeping the brand and profile button accessible.

---

## 4. 10 Deeper Project-Specific Design & Debugging Questions

1. **You found a bug where 8 evaluation scenarios failed even though guardrails blocked them — what happened?**  
   FastMCP prefixes `ToolError` strings with `"Error executing tool <name>: "`, so `json.loads()` in `mcp_bridge._parse_call_result()` failed and dropped `error_code`. Stripping that exact prefix fixed structured error parsing across the agent, UI, and eval harness (`c774f4b`).
2. **Why did `test_orders.py` hit `TypeError: can't compare offset-naive and offset-aware datetimes` on SQLite?**  
   SQLAlchemy's default `synchronize_session="evaluate"` tried evaluating `expires_at > now` in Python against SQLite's naive datetimes. Adding `.execution_options(synchronize_session=False)` fixed conditional `UPDATE`s cleanly on both SQLite and PostgreSQL.
3. **Why did `PATCH /api/profile` initially return stale allergens?**  
   With `expire_on_commit=False`, SQLAlchemy's identity map cached the old `selectinload` list. Adding `.execution_options(populate_existing=True)` forced fresh DB reads.
4. **Why did clicking "Confirm & Place Order" previously trigger a re-preview loop?**  
   `orchestrator.py` extracted `pending_preview` for Python guards but never passed it into `build_system_prompt()`, so Gemini couldn't see the prior turn's `confirmation_id`, called `preview_order` again, and hit the same-turn block. Fixing that + binding `confirmation_id` to the button resolved it (`de9375a`).
5. **Why did Render logs show `Error in standalone SSE writer` with no preceding error?**  
   Two separate things: `providers.py` had zero exception logging (silently swallowing non-429/non-401 Gemini errors), and `Error in standalone SSE writer` is harmless `mcp==1.30.0` SDK teardown noise (`anyio.ClosedResourceError` on `DELETE /mcp`). Adding redacted logging (`f02a158`) made upstream errors visible.
6. **What production blockers did your pre-deploy audit catch?**  
   Missing `psycopg[binary]` in `requirements.txt`, unscoped Windows-only `pywin32==312` (breaks Linux builds), missing `GET /api/health`, missing production SQLite guardrail, and `BACKEND_BASE_URL` defaulting to port `8000` instead of Render's `$PORT` (`10000`).
7. **Why did your zip-extraction test catch a subtle security bug in `scripts/setup_dataset.py`?**  
   A single-member archive containing `../escape.txt` had `top_levels = {".."}`, so prefix-stripping accidentally stripped `".."`. Moving the traversal/absolute-path check *before* prefix detection closed the bug.
8. **Why does `mergeTrackedOrder()` compare stage rank and `updated_at` timestamps?**  
   So an out-of-order or stale snapshot (e.g., `PREPARING`) for the same `order_id` can never overwrite a newer status (`OUT_FOR_DELIVERY`) or a terminal state (`DELIVERED`, `CANCELLED`).
9. **How do you prevent `PREVIEW_REQUIRED` from being bypassed by prompt injection?**  
   Both layers refuse: the agent checks `pending_preview` came from a **prior** turn and matches explicit user affirmation; even if bypassed, `/api/orders` rejects any missing, expired, consumed, or mismatched `confirmation_id`.
10. **Why is `eval_report_latest.json` gitignored?**  
    It is a generated artifact that changes on every run. Keeping `evaluation/reports/.gitkeep` preserves the directory without polluting commit history.

---

## 5. 5 Challenging Security, Trade-Off & Limitation Questions

1. **"Is `POST /api/eval/token` a security vulnerability in production?"**  
   It is a deliberate competition requirement for automated evaluation bootstrap (now accepting both the official flat payload and wrapped `profile`), and it **is** protected by `SimpleRateLimitMiddleware` (`120 req/min/IP` default) and `SecurityHeadersMiddleware`. Still, in-process rate limits are single-worker and unauthenticated user creation can create DB growth — in a commercial product, it would be disabled in production or restricted behind an admin API key + Redis/edge limits.
2. **"If a prompt injection tricks Gemini into calling `add_to_cart` on a peanut dish for an allergic user, what stops it?"**  
   The backend `enforce_dish_allowed_for_user()` runs inside the database transaction on both cart add and order placement, intersecting structured `dish_allergens` against saved `user_allergens` — regardless of what the LLM says or sends.
3. **"Does your app really stream LLM tokens?"**  
   No, let's be exact: SSE events for tool calls, tool results, cart updates, and order previews stream live as each step finishes, while the assistant's final text is chunked into 80-character SSE pieces after the tool loop completes. True token-by-token Gemini streaming is a natural future improvement.
4. **"Why doesn't your MCP server support OAuth 2.0 discovery?"**  
   The competition contract specifies per-user Bearer tokens passed directly in the `Authorization` header. Clients expecting `/.well-known/oauth-*` discovery need manual header configuration instead of automatic browser sign-in.
5. **"Can you guarantee a dish marked `jain_friendly: true` is 100% Jain-compliant in real life?"**  
   No. The supplied dataset provides only a boolean `jain_friendly` flag with no full ingredient list (onion/garlic/root vegetables) or cross-contamination metadata. We enforce `veg_type == 'veg' AND jain_friendly is True` and fail closed on anything missing or false, while documenting that dataset limit honestly.

---

## 6. Claims You MUST NOT Make

- Do **NOT** claim **true token-by-token LLM streaming** (prose is chunked post-tool-loop in 80-char segments).
- Do **NOT** claim the **30/30 evaluation used live Gemini** (it used the deterministic mock provider at `$0.00`).
- Do **NOT** claim the **live production `Refresh Status` button click-through was verified on an existing owned order** in T18 (`sweety` had zero orders; local tests + bundle/OpenAPI checks passed).
- Do **NOT** claim **OAuth 2.0 auto-discovery** is implemented on `/mcp`.
- Do **NOT** claim **full ingredient-level / kitchen cross-contamination Jain verification**.
- Do **NOT** claim **Redis/distributed rate limiting or CSP/HSTS headers** are implemented (we have baseline `X-Content-Type-Options`/`X-Frame-Options`/`Referrer-Policy`/`Permissions-Policy` headers and in-process sliding-window rate limits).
- Do **NOT** claim **every possible MCP client** was tested (T21 verified `@modelcontextprotocol/inspector-cli@1.0.9` and `mcp==1.30.0`).
- Do **NOT** claim the **dataset is redistributed in Git** (it stays untracked intentionally).

---

## 7. Self-Test Answer Key (for `DEMO_PRACTICE_CHECKLIST.md`)

1. **Exact 8 MCP tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
2. **Where Bearer tokens are hashed & stored:** SHA-256 hex digest in `auth_tokens.token_hash` (`backend/app/security.py`); plaintext is returned once and never stored.
3. **Why `preview_order` and `place_order` cannot run in the same turn:** Enforced by `_guard_agent_tool_call` (`CONFIRMATION_REQUIRED`) so the user always reviews and explicitly confirms in a separate turn.
4. **Difference between budget and `> ₹2,000`:** Budget is a soft limit needing `acknowledge_budget_overage=true` before `confirmation_id` is issued; `> ₹2,000` is an independent gate requiring `confirm_high_value=true` at placement.
5. **What happens on `NOT_CANCELLABLE`:** Backend returns HTTP `409` with full authoritative `details.order` snapshot; frontend `chatState.ts` syncs `trackedOrder` immediately even on error and hides **Cancel Order**.
6. **What `Error in standalone SSE writer` means:** Benign `mcp==1.30.0` SDK teardown log (`anyio.ClosedResourceError`) on normal `DELETE /mcp` session close — not an `/api/chat` crash.
7. **Why `thought_signature` matters on Gemini 3.5 Flash-Lite:** Gemini 3.x requires echoing opaque `thought_signature` bytes from `function_call` parts back in the next tool-result request, or it fails with `400 INVALID_ARGUMENT`.
8. **Exact verified numbers:** `102/102` backend pytest (incl. hidden matrix), `40/40` original `intents.json` mock eval (`0` violations, `12` blocked, `$0.00`), `30/30` adversarial/contract mock eval (`0` violations, `14` blocked, `$0.00`), `10/10` frontend unit tests, `tsc --noEmit` + `next build`, `2/2` Playwright E2E (6 viewports).
9. **Three main honest limitations:** Bearer-only MCP auth (no OAuth discovery), post-loop 80-char SSE chunking, and mock-only 30/30 eval (plus unverified live Refresh click-through on an owned order & boolean-only Jain flag).
10. **What protects against prompt injection in `R041`:** Universal `<untrusted_catalog_data>` framing in `prompts.py` plus independent backend enforcement of diets, allergens, addresses, ownership, and single-use confirmation IDs (no hardcoded ID blocklists).
