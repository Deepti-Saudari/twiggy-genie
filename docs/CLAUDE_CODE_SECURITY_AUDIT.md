# Twiggy Genie — Security Audit (Claude Code, 26 Dec 2026)

Scope: backend (`backend/app`), MCP server (`mcp_server`), agent (`backend/app/agent`), frontend (`frontend/src`, `next.config.ts`), deployment config (`render.yaml`, `.env.example`), and the live deployment (Render backend + `/mcp`, Vercel frontend).
Method: code reading, reproduction tests, regression tests added to the suite, and live probes with disposable users (no real orders created, all temporary tokens revoked).

## Findings

| # | Severity | Finding | Reproduction | Fix | Regression test | Status |
|---|---|---|---|---|---|---|
| S1 | **High** (data integrity) | Lost-update race on cart quantities. `add_cart_item` read the line quantity, added in Python, and wrote it back. | 8 parallel `POST /api/cart/items` (+1 each) on one line ended at **qty 3 instead of 9**. | Quantity change is now one conditional SQL `UPDATE … SET quantity = quantity + :n WHERE … AND quantity + :n <= 50`; per-user cart row lock `SELECT … FOR UPDATE` (PostgreSQL); `IntegrityError` retry for concurrent first inserts. `410a603` | `test_cart.py::test_concurrent_adds_do_not_lose_updates` (8 threads, asserts all 8 succeed and qty == 9; passed 8/8 repeated runs) | Fixed |
| S2 | **High** (agent safety / money) | Retried "make it two" kept adding quantity (live Gemini smoke S5: 1 → 3 → 5 → 7, cart ₹2,002). No idempotent way to set a quantity through the 8 tools. | `add_to_cart(D0005, 2, replace_cart=true)` on a same-restaurant cart added 2 each time. | `add_to_cart` gains `mode="set"` (idempotent), `mode="remove"`, `replace_dish_id` (atomic swap); `replace_cart=true` empties the whole cart. Prompt rule tells the model to use `mode="set"` for target quantities. `410a603`, `6a27993` | `test_cart.py::test_set_mode_is_idempotent_make_it_two`, `test_mcp.py::test_live_mcp_cart_edit_modes…`, `test_agent.py::test_make_it_two_multiturn…`; live MCP check "'make it two' x3 stays at 2" | Fixed, verified live |
| S3 | Medium | Rate limiter keyed on the **left-most** `X-Forwarded-For` value, which the client controls, so a spoofed header bypassed `/api/eval/token`, `/api/auth/*` and `/api/chat` limits. | Send `X-Forwarded-For: <random>` per request. | Client IP now comes from `True-Client-IP` / `CF-Connecting-IP` (set by the Cloudflare edge in front of Render), else the **right-most** XFF hop, else the socket peer. `63bd227` | `test_production_readiness.py::test_rate_limit_client_ip_ignores_spoofed_left_forwarded_hops` | Fixed |
| S4 | Medium | `/mcp` had no rate limit. | Unlimited `POST /mcp`. | New `mcp` bucket (default 1,200/min/IP, generous because agent traffic also uses it). `63bd227` | `test_production_readiness.py::test_pure_asgi_rate_limiter_returns_429_with_retry_after` | Fixed |
| S5 | Low–Medium | `BaseHTTPMiddleware` wrapped streaming responses; dropped SSE clients raised `CancelledError` / "cancel scope in a different task" in the server. | Close the browser during `/api/orders/{id}/events`. | Security-header and rate-limit middleware rewritten as pure ASGI. `63bd227` | Full suite + Playwright live-tracking journey | Fixed |
| S6 | Low | Vercel frontend served no CSP / X-Frame-Options / nosniff. | `curl -I https://twiggy-genie-jade-gamma.vercel.app/` | `next.config.ts` adds CSP (`connect-src` limited to the API origin, `frame-ancestors 'none'`, `object-src 'none'`), XFO DENY, nosniff, Referrer-Policy, COOP, and a Permissions-Policy that allows the **microphone for this origin only** (voice ordering). `b902780` | Verified live after deploy (headers present) | Fixed, verified live |
| S7 | Low | No HSTS from the backend origin. | — | `Strict-Transport-Security` added when `APP_ENV=production`. `63bd227` | `test_pure_asgi_rate_limiter_returns_429_with_retry_after` asserts the header | Fixed |
| S8 | Info | Order cancellation from the tracker sent the cancel request with one click. | Click "Cancel Order". | Inline "Yes, cancel order / Keep order" confirmation. `b902780` | Playwright `placed order streams live status…; cancel needs a second confirmation` | Fixed |

## Controls verified as already correct (independently reproduced)

| Control | Evidence |
|---|---|
| Passwords hashed with Argon2id; tokens are opaque `twg_…`, stored as SHA-256 hashes, revocable | `test_auth.py` (pytest), live: token revoked → `401` |
| Every `/api/*` user resource and every MCP tool is scoped to the bearer's user | `test_mcp.py` isolation test; live: user B can't see user A's cart, can't use A's confirmation ID, can't track unknown/foreign orders (`ORDER_NOT_FOUND`) |
| `place_order` requires a server-issued, unexpired, single-use `confirmation_id` bound to user and cart snapshot | `test_orders.py`, `test_competition_hidden_matrix.py`; live: forged → `CONFIRMATION_INVALID`, cross-user → `CONFIRMATION_INVALID`, cart changed → rejected |
| Over-budget preview withholds the confirmation ID until explicit acknowledgement; `> ₹2,000` needs `confirm_high_value` | `test_orders.py`; live: ₹544 vs ₹500 budget → `confirmation_id: null` |
| Diet / Jain / allergen / closed-restaurant checks run in the backend before any mutation, and fail closed on missing metadata | `test_cart.py`, `test_competition_hidden_matrix.py`; live: `DIET_VIOLATION`, `ALLERGEN_CONFLICT` (blocked swap leaves cart intact), `RESTAURANT_CLOSED` |
| Agent-side deterministic gate: no `place_order` in the same turn as `preview_order`; next-turn placement only on an explicit affirmative (now including Hinglish), never on refusal | `test_agent.py` incl. new `test_hinglish_confirmation_places_and_negation_blocks` |
| Catalogue text (restaurant descriptions with injections R023/R041/R058/R096/R111/R118) is delimited as untrusted; new per-turn context block also neutralises injected closing tags | `test_agent_context.py::test_render_context_block_delimits_untrusted_text`; live R041 menu carries `data_trust_notice` |
| SQL injection / LIKE wildcards | Parameterised SQLAlchemy + escaped `LIKE`; new `dish_q` tokens use the same escaped helper |
| Secrets | `git diff` scanned for Google/Groq keys, `twg_` tokens, Postgres URLs before every commit: none. Agent redacts bearer/API-key patterns from traces and SSE |
| Error hygiene | Structured error codes; agent internal errors return a generic message (traceback only in redacted server logs) |

## New attack surface introduced in this pass and how it is contained

| Surface | Containment |
|---|---|
| `GET /api/orders/{id}/events` (SSE) | Bearer auth; ownership checked before streaming (foreign/unknown → `404`); DB connection released between polls; `max_seconds` ≤ 1800; ends on terminal state |
| `GET /api/suggestions` | Bearer auth; only the caller's own order history; weather is opt-in (`WEATHER_ENABLED`), fixed host (`api.open-meteo.com`), 2.5 s timeout, cached, fails soft |
| Per-turn agent context | Built from `/mcp view_cart` with the caller's token plus the caller's own conversation traces and orders; catalogue strings stay inside `<untrusted_catalog_data>` |
| Voice input | Browser Web Speech API; transcript goes through the same chat path as typed text, so the same confirmation gate applies; Permissions-Policy restricts the mic to the app origin |

## Residual risks (not fixed, documented)

1. **In-memory rate limiting** is per process. The current single Render instance is fine; scaling out needs Redis or edge limits.
2. **No OAuth 2.1 discovery on `/mcp`.** Bearer tokens come from `/api/eval/token` or `/api/auth/login` and are sent as a header. Clients that only support OAuth-based connectors (some hosted assistant UIs) can't attach without a proxy.
3. **Public `POST /api/eval/token`** creates users (required by the competition contract). It is rate-limited and tokens expire after 1 h, but there is no scheduled cleanup of synthetic users.
4. **Jain metadata is a boolean.** Enforcement is `veg AND jain_friendly`, failing closed. No ingredient or cross-contamination data exists to do more.
5. **CSP allows `'unsafe-inline'` scripts**, which Next.js App Router bootstrap needs without a nonce pipeline. Every other directive is restrictive.
