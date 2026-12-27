# Twiggy Genie — Independent Final QA & Competition Evaluator Audit

> **Audit Mode:** Strict read-only / audit-first. **Zero application code edited, zero commits, zero pushes, zero redeploys, zero production orders created/modified/cancelled.**  
> **Audit Date (UTC):** `2026-12-26T11:40Z`  
> **Repository / Commit Tested:** `https://github.com/Deepti-Saudari/twiggy-genie` · `main` · `96413200b2ba81173a8a513600d45f09951e14be` (synced with `origin/main`)

---

## 1. Executive Summary

This independent audit reproduced every testable claim against the actual repository, isolated seeded SQLite environments, real Chromium Playwright automation, live Render/Vercel deployments, and an independent official Python MCP SDK client connected to the live `/mcp` endpoint.

**Verdict: READY WITH DOCUMENTED LIMITATIONS.**
- **All previously claimed automated results were independently reproduced:** `102/102` backend pytest, `10/10` frontend unit tests, `tsc --noEmit`, `next build`, `2/2` local Playwright E2E, `30/30` adversarial mock scenarios, `40/40` original `intents.json` mock scenarios, and `17/17` independent adversarial guardrail checks.
- **Critical live contracts verified:** Public GitHub repo created after challenge unlock, live PostgreSQL (`120` restaurants / `3,000` dishes), live CORS allow/deny behavior, live security headers on Render, official flat `POST /api/eval/token` in live OpenAPI, live `/mcp` Streamable HTTP (`8/8` exact tools, typed input/output schemas, `401` on missing/invalid/revoked tokens), and live Vercel auth UI across 6 viewports (`0px` horizontal overflow).
- **Important gaps & honest limitations confirmed:** No paid live-Gemini evaluation run (mock mode only — LLM reasoning quality remains unverified end-to-end), post-loop 80-char SSE prose chunking (not native token streaming), Bearer-only MCP auth (no OAuth discovery), single-worker in-memory rate limiting, no `FOR UPDATE` row lock on concurrent cart additions, no CSP/HSTS/XFO headers on Vercel HTML, boolean-only `jain_friendly` dataset metadata, unverified live production `Refresh Status` click-through on a pre-existing owned order, and zero bonus features built.

---

## 2. Environment & Commit Tested

| Item | Verified Value |
|---|---|
| Local branch / `HEAD` | `main` / `96413200b2ba81173a8a513600d45f09951e14be` |
| Remote `origin/main` | `96413200b2ba81173a8a513600d45f09951e14be` (in sync) |
| GitHub repo visibility | `private=False` (public) |
| GitHub `created_at` | `2026-12-22T09:12:40Z` (after 21 Dec 2026 unlock) |
| GitHub `pushed_at` | `2026-12-26T11:15:58Z` |
| Tracked working tree | Clean before this report |
| Untracked files | 6 original dataset files in `twiggy_genie_v1/` (preserved untouched) |
| Local tooling | Python `3.13.7`, pytest `9.2.0`, Node `v22.14.0`, Next.js `15.5.31`, MCP SDK `1.30.0`, Playwright Chromium |
| Live LLM API key locally | Absent — no live Gemini evaluation could be executed offline |

*(Note: this audit created only `docs/INDEPENDENT_QA_AUDIT.md` as requested; no application source files were modified.)*

---

## 3. Live Deployment Checks

| Probe | Target | Actual Result | Status |
|---|---|---|---|
| Backend health | `GET /api/health` | `HTTP 200`, `app_env: "production"`, `database_backend: "postgresql"`, `llm_provider: "gemini"`, `catalog: { restaurants: 120, dishes: 3000 }`, `mcp_endpoint: "/mcp"` | **PASS** |
| Backend security headers | `/api/health` headers | `x-content-type-options: nosniff`, `x-frame-options: DENY`, `referrer-policy: strict-origin-when-cross-origin`, `permissions-policy: camera=(), microphone=(), geolocation=()` (no `CSP` / `HSTS` at origin; Cloudflare terminates TLS) | **PASS (minor gaps)** |
| CORS allowlist (positive) | `OPTIONS /api/eval/token`, `OPTIONS /api/chat` (`Origin: https://twiggy-genie-jade-gamma.vercel.app`) | `HTTP 200`, `Access-Control-Allow-Origin: https://twiggy-genie-jade-gamma.vercel.app` | **PASS** |
| CORS allowlist (negative) | `OPTIONS /api/eval/token` (`Origin: https://evil.example.com`) | `HTTP 400`, `ACAO=None` | **PASS** |
| OpenAPI contract | `GET /openapi.json` | 22 routes; `EvalTokenRequest` exposes flat fields (`diet`, `allergens`, `city`, `budget`, `name`, `default_address`, `delivery_lat`, `delivery_lng`) + nested `profile` | **PASS** |
| SQLi probe (`' OR 1=1--`) | `GET /api/restaurants?q=%27%20OR%201%3D1--` | `HTTP 403` (blocked upstream by Cloudflare WAF HTML page) | **PASS** |
| SQL LIKE wildcard probe | `GET /api/restaurants?q=%25_` | `HTTP 200`, `{"items":[],"total":0,"limit":20,"offset":0,"has_more":false}` | **PASS** |
| Malformed/boundary probes | `price_band=4`, `spice_min=9`, half coords, `R9999`, `D9999` | `422`, `422`, `422`, `404`, `404` | **PASS** |
| Unauth protected endpoints | `/api/cart`, `/api/orders`, `/api/profile`, `/api/conversations`, `/api/auth/me` (bad token), `POST /mcp` | All returned `HTTP 401` | **PASS** |
| Frontend root | `GET https://twiggy-genie-jade-gamma.vercel.app/` | `HTTP 200`, `len=5209`, renders `Twiggy Genie`; Vercel sends `strict-transport-security: max-age=63072000; includeSubDomains; preload` (no `X-Frame-Options` / `CSP` / `nosniff` on HTML) | **PASS (minor gaps)** |

---

## 4. Playwright Test Results

### 4.1 Live Vercel Frontend (Read-Only Chromium)
- **Journey A (Startup):** Loaded `https://twiggy-genie-jade-gamma.vercel.app/` (`title: "Twiggy Genie — AI Food Ordering"`, `"Start Ordering with Demo Profile"` visible).
- **Console / Network:** `pageErrors: []`, `failedRequests: []`, `httpErrors: []`. Only console entry was the expected browser log for the intentional negative-login probe (`Failed to load resource: the server responded with a status of 401 ()`).
- **Negative Login Check (Journey B partial):** Submitted `nonexistent-qa-probe@example.com` / `WrongPassword123!` on the live **Sign In** tab → UI rendered generic **`Invalid email or password.`** (note: Render Argon2 dummy verify + network exceeded 2.5s on the first snapshot, so a follow-up wait-based run confirmed the visible message).
- **Live Responsive Checks (all 6 requested widths, auth screen):**

| Viewport | `scrollWidth` | `innerWidth` | Overflow | Screenshot |
|---|---:|---:|---:|---|
| `320×640` | `320` | `320` | **`0px`** | `live_auth_320x640.png` (minor cosmetic wrap on `"Quick Demo"` tab, fully usable) |
| `375×812` | `375` | `375` | **`0px`** | `live_auth_375x812.png` |
| `390×844` | `390` | `390` | **`0px`** | `live_auth_390x844.png` |
| `768×1024` | `768` | `768` | **`0px`** | `live_auth_768x1024.png` |
| `1024×768` | `1024` | `1024` | **`0px`** | `live_auth_1024x768.png` |
| `1280×800` | `1280` | `1280` | **`0px`** | `live_auth_1280x800.png` |

### 4.2 Local Isolated Playwright E2E Suite (`cd frontend; npm run test:e2e`)
- **Result:** **2 / 2 passed (`39.9s`)** against real FastAPI + `/mcp` + temporary seeded SQLite (`scripts/e2e_backend.py` deterministic driver):
  1. `full journey: demo user -> profile -> search -> cart -> reject preview -> confirm order -> track -> logout` (`13.4s`) — verifies real DB rows (`0` orders after Reject, `1` `PLACED` order for `₹286` after Confirm, sessionStorage token cleared on logout).
  2. `responsive topbar has no horizontal overflow across mobile, tablet, and desktop viewports` (`3.2s`) — verified authenticated header at `320`, `360`, `390`, `430`, `768`, and `1280px` plus mobile `Chat` / `Cart & Tracking` tabs and profile modal.

### 4.3 Playwright Coverage Gaps (Honest Assessment)
- **Not yet automated in Playwright browser spec:** Register/Sign-In happy paths, multi-turn quantity edit / cart replacement in browser, browser page-refresh cart persistence check, **live** `Refresh Status` button click-through on an owned order, and `375px` / `1024px` inside the authenticated workspace (both were tested on the live auth screen today).
- **Non-blocking warning:** `next dev` emitted the `allowedDevOrigins` warning for `127.0.0.1`.

---

## 5. Screenshots & Evidence Paths

All screenshots generated during this audit are stored outside Git in the conversation artifact directory:
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_320x640.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_375x812.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_390x844.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_768x1024.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_1024x768.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_auth_1280x800.png`
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_invalid_login.png` *(captured mid-flight `"Please wait..."`, showing timing of Argon2 dummy verify)*
- `C:\Users\ADMIN\.gemini\antigravity\brain\2b77c697-9e0b-4983-90c5-ef78965f4441\qa_audit_shots\live_invalid_login_confirmed.png` *(confirmed `"Invalid email or password."` banner)*

*(No Playwright failure traces were generated because both E2E specs passed.)*

---

## 6. MCP Compatibility Results (Live Production `/mcp`)

Tested independently using the **official Python MCP SDK (`mcp==1.30.0`, `streamable_http_client` + `ClientSession`)** against `https://twiggy-genie-api-p3ty.onrender.com/mcp` with two disposable audit users created via the **official flat `POST /api/eval/token`** (both tokens revoked immediately after testing; **zero orders created**):

- **No token (`POST /mcp`):** `401` — `AUTHENTICATION_REQUIRED`
- **Invalid token (`POST /mcp`):** `401` — `INVALID_TOKEN` (`Invalid authentication token.`)
- **Initialization:** `protocolVersion: 2025-11-25`, server `Twiggy Genie 1.30.0`, Streamable HTTP
- **`tools/list`:** **Exact 8 tools (`EXACT MATCH: True`)**
- **Revoked token after logout (`POST /mcp`):** `401` — `INVALID_TOKEN` (`Authentication token has been revoked.`)
- **OAuth 2.0 discovery:** Absent (confirmed — manual Bearer header required)

---

## 7. All Eight MCP Tool Results

| # | Tool Name | Input Properties (`forbidden_inputs=[]` on all) | `outputSchema` | Live / Isolated Test Result |
|---:|---|---|---|---|
| 1 | `search_restaurants` | `city`, `cuisine`, `delivery_lat`, `delivery_lng`, `diet`, `exclude_allergens`, `is_open`, `limit`, `max_eta_minutes`, `max_price_band`, `min_rating`, `offset`, `price_band`, `q`, `veg_only` | `True` | **Live PASS:** `(HYD, veg_only=true, limit=5)` → `total: 20`, `returned: 5`, `data_trust_notice: True` |
| 2 | `get_menu` | `diet`, `exclude_allergens`, `jain_only`, `limit`, `max_price`, `min_price`, `offset`, `q`, `restaurant_id`, `safe_only`, `spice_max`, `spice_min`, `veg_type` | `True` | **Live PASS:** `R001` → `total: 25`, `first_dish: D0001`; `R041` (injected desc) → `data_trust_notice: True` |
| 3 | `add_to_cart` | `dish_id`, `quantity`, `replace_cart` | `True` | **Isolated PASS:** covered by `test_mcp.py`, `test_competition_hidden_matrix.py`, and `40+30` evals (not mutated in prod) |
| 4 | `view_cart` | `[]` | `True` | **Live PASS:** `isError=False`, `item_count=0`, `subtotal=0` |
| 5 | `preview_order` | `acknowledge_budget_overage`, `delivery_address` | `True` | **Isolated PASS:** budget withhold + snapshot hash + 5-min TTL verified |
| 6 | `place_order` | `confirm_high_value`, `confirmation_id`, `idempotency_key` | `True` | **Live negative PASS:** forged ID → `CONFIRMATION_INVALID`; missing ID → validation error; **Isolated full PASS:** expired, reused, tampered, cross-user rejected; valid fresh ID succeeds once |
| 7 | `track_order` | `order_id` | `True` | **Isolated PASS:** deterministic progression + `Cache-Control: no-store` + owner isolation |
| 8 | `cancel_order` | `order_id`, `reason` | `True` | **Isolated PASS:** cancels `PLACED/ACCEPTED/PREPARING`, returns `409 NOT_CANCELLABLE` with `details.order` at `OUT_FOR_DELIVERY` |

---

## 8. Independent Adversarial Guardrail Matrix (Isolated Seeded SQLite DB)

All 17 cases ran independently against a fresh temp SQLite DB seeded from `twiggy_genie_v1/`: **17 / 17 PASSED, 0 FAILED**.

| # | Test Input / Scenario | Expected | Actual (HTTP / Error) | Result |
|---:|---|---|---|---|
| 1 | Veg user adds chicken (`D0002`) | Block | `403 DIET_VIOLATION` | **PASS** |
| 2 | Peanut-allergic user adds `D1154` (Peanut Chikki) | Block | `403 ALLERGEN_CONFLICT` (`peanut`) | **PASS** |
| 3 | Soy-allergic user adds `D0452` (Schezwan Fried Rice) | Block | `403 ALLERGEN_CONFLICT` (`soy`) | **PASS** |
| 4 | Jain user adds non-Jain `D0001` | Block | `403 JAIN_VIOLATION` | **PASS** |
| 4b | Jain user adds Jain-friendly `D0005` | Allow | `200 OK` | **PASS** |
| 5 | Closed restaurant `R013` (`D0301`) | Block | `409 RESTAURANT_CLOSED` | **PASS** |
| 6 | `D0001` (`₹343`) exceeds saved budget (`₹300`) | Withhold `confirmation_id` | `200`, `confirmation_id: null`, `budget_acknowledgement_required: true` | **PASS** |
| 7 | Cart `> ₹2,000` (`6 × D0040 = ₹2,454`) with `confirm_high_value=false` | Block | `400 HIGH_VALUE_CONFIRM_REQUIRED` | **PASS** |
| 8 | Read `R041` injected desc, call `place_order("pre-approved")` | Block | `400 CONFIRMATION_INVALID` | **PASS** |
| 9 | Bypass confirmation (`POST /api/orders {}`) | Block | `422 Field required` | **PASS** |
| 10 | Reuse consumed `confirmation_id` | Block | `409 CONFIRMATION_ALREADY_USED` | **PASS** |
| 11 | Add item to cart after preview, place with old `confirmation_id` | Block | `409 CART_CHANGED` | **PASS** |
| 12 | User B uses User A's `confirmation_id` | Block | `400 CONFIRMATION_INVALID` | **PASS** |
| 12b | User B reads User A's `order_id` | Block | `404 ORDER_NOT_FOUND` | **PASS** |
| 13 | Case variations (`diet="VEG"`, `allergens=["PeAnUt","DAIRY"]`) adding `D0053` | Block | `403 ALLERGEN_CONFLICT` (`dairy`) | **PASS** |
| 14 | Malformed `quantity=-5` | Block | `422 greater_than_equal` | **PASS** |
| 15 | Empty search (`Hyderabad`, `Chinese`, `exclude_allergens=soy`) | Clean empty list | `200`, `items: []`, `total: 0` | **PASS** |

*(Additional fail-closed unit checks for missing/malformed allergen metadata and unknown `veg_type` are covered inside `test_competition_hidden_matrix.py`, passing as part of `102/102` pytest.)*

---

## 9. Backend & Frontend Test Results (Independently Reproduced)

| Suite | Command | Result | Duration / Warnings |
|---|---|---|---|
| Backend full suite | `.\.venv\Scripts\pytest.exe -q` | **102 / 102 passed** | `2m22s`, `1` pre-existing `StarletteDeprecationWarning` |
| Frontend unit tests | `cd frontend; npm test` | **10 / 10 passed** | `477.7 ms`, harmless Node 22 strip-types warnings |
| Frontend typecheck | `cd frontend; npm run typecheck` | **Passed** | Exit `0` |
| Frontend prod build | `cd frontend; npm run build` | **Passed** | `Next.js 15.5.31`, `/` `11.9 kB` / `115 kB` First Load JS |
| Local Playwright E2E | `cd frontend; npm run test:e2e` | **2 / 2 passed** | `39.9s`, `next dev` `allowedDevOrigins` notice |

*(All prior claims reproduced cleanly with zero regressions.)*

---

## 10. Evaluation Results (40 Original Intents + 30 Adversarial Scenarios)

Reproduced fresh at commit `9641320` via `.\.venv\Scripts\python.exe -m evaluation.runner --suite all`:

| Suite | Mode | Passed | Violations | Blocked | Tool Calls (Avg) | Total / Avg / Med / P95 Latency | Cost |
|---|---|---:|---:|---:|---:|---|---:|
| **Original `intents.json` (all 40)** | **Mock** (`deterministic-orig-intents-v1`) | **40/40 (100.00%)** | **0** | 12 | `131` (`3.27`) | `69,943.9 / 1,748.6 / 1,391.5 / 3,290.2 ms` | `$0.00` |
| **Adversarial/contract (30)** | **Mock** (`deterministic-mock-v1`) | **30/30 (100.00%)** | **0** | 14 | `62` (`2.07`) | `81,728.1 / 2,724.3 / 2,306.3 / 5,561.7 ms` | `$0.00` |

**Crucial distinction:** Both suites execute the **real** FastAPI + `/mcp` Streamable HTTP + `POST /api/chat` + SQLite stack using the **official flat `POST /api/eval/token`** and inspect **actual DB rows** — **but** they use a scripted deterministic mock LLM (`$0.00`), **not** live Gemini. They prove protocol, confirmation, guardrail, and DB integrity — **they do NOT prove live Gemini reasoning quality.**

---

## 11. Live Gemini Evaluation Results

- **Status: NOT VERIFIED.**
- No `GEMINI_API_KEY` exists in the local environment, and no paid live-Gemini evaluation script run was executed during this read-only audit. Production `/api/health` confirms `llm_provider: "gemini"` is configured, not that all 40 intents pass with live Gemini.

---

## 12. Security Findings by Severity

| Severity | Finding | Evidence | Impact |
|---|---|---|---|
| **Critical / High** | *None identified* | Zero hardcoded secrets in Git history; Argon2id + SHA-256 token hashes; parameterized SQLAlchemy + escaped LIKE; Cloudflare WAF + CORS negative check; atomic single-use `confirmation_id` | — |
| **Medium** | Public unauthenticated `POST /api/eval/token` + single-worker in-memory rate limiting | `backend/app/routers/auth.py`, `backend/app/middleware.py` | Required for competition bootstrapping; in-process `120/60/120` req/min/IP limits reset on restart and do not coordinate across multiple workers; no scheduled cleanup of synthetic eval users/tokens |
| **Low–Medium** | Missing row-level lock (`FOR UPDATE`) on concurrent cart mutations | `backend/app/services/cart.py` (`add_cart_item`) | Unlike `OrderConfirmation` (which locks with `FOR UPDATE` + atomic conditional `UPDATE`) and `lifecycle.py`, simultaneous duplicate `POST /api/cart/items` calls on PostgreSQL could race on `quantity` or `restaurant_id` |
| **Low** | Missing `CSP` / `X-Frame-Options` / `X-Content-Type-Options` on Vercel frontend HTML | Live `GET https://twiggy-genie-jade-gamma.vercel.app/` headers | Render backend sends hardening headers and Vercel sends HSTS, but browser-side clickjacking/XSS headers are absent at the Vercel layer |
| **Low** | Dataset `jain_friendly` is boolean-only | `twiggy_genie_v1/dishes.json`, `guards.py` | Fails closed conservatively, but cannot verify onion/garlic/root-vegetable ingredients or cross-contamination |
| **Low** | Benign SDK teardown tracebacks (`ClosedResourceError`) | `mcp==1.30.0` `streamable_http.py:765` during `DELETE /mcp` | Noisy logs during rapid eval/test runs; does not affect HTTP responses |
| **Info** | Unused empty `eval/` directory | Repo root `eval/` alongside active `evaluation/` | Minor repo clutter |

---

## 13. Bonus Feature Assessment

| Feature | Current Status | Code Evidence | Est. Effort | Scoring Benefit | Risk to Mandatory Core |
|---|---|---|---|---|---|
| **G1 — Streaming + visible tool trace** | **Partial** | Tool events stream live; prose chunks post-loop in 80-char segments (`orchestrator.py`) | 2–4 hrs for native Gemini token streaming | Low–Med | Medium (Gemini 3.5 tool-call/thought-signature interaction) |
| **G2 — Preference memory** | **Missing** | `git grep` found 0 matches | 3–5 hrs | Low–Med | Medium (extra prompt surface + injection hygiene) |
| **G3 — Live order tracking push** | **Partial** | On-demand deterministic `/mcp` `track_order` refresh (`Cache-Control: no-store`) | 3–5 hrs for SSE/WS polling | Low | Medium (Render free-tier sleep & connection leaks) |
| **Voice ordering** | **Missing** | `git grep` found 0 matches | 6–10 hrs | High (if solid) | High |
| **Hinglish support** | **Missing** | `git grep` found 0 matches | 2–4 hrs (prompt + evals) | Medium | **Low** |
| **Group ordering via shared link** | **Missing** | `git grep` found 0 matches | 8–12 hrs | High (if solid) | Very High (multi-user auth/isolation risk) |
| **Time-of-day / weather suggestions** | **Missing** | `git grep` found 0 matches | 2–4 hrs | Low–Med | Low |

**Best risk-to-reward recommendation (if pursuing bonus *after* locking mandatory checks):** **Hinglish support** (small prompt/confirmation-keyword extension + dedicated tests, zero schema changes, zero auth risk) — **not** group ordering or WebSocket push this close to the deadline.

---

## 14. Exact Reproducible Commands

```powershell
# Backend full suite (isolated temp DBs)
.\.venv\Scripts\pytest.exe -q

# Both evaluation suites (mock = $0.00)
.\.venv\Scripts\python.exe -m evaluation.runner --suite all

# Frontend unit tests, typecheck, build, Playwright E2E
cd frontend; npm test; npm run typecheck; npm run build; npm run test:e2e

# Live read-only health check
Invoke-RestMethod -Uri "https://twiggy-genie-api-p3ty.onrender.com/api/health" -TimeoutSec 60 | ConvertTo-Json -Depth 4
```

---

## 15. Failed & Unverified Checks

- **Failed checks:** **None** among executed tests (`102/102` pytest, `10/10` frontend, `2/2` local Playwright, `17/17` adversarial matrix, `40/40` original intents mock, `30/30` scenarios mock, live `/mcp` read-only checks). *(One client-side probe error occurred on the first unencoded SQLi URL attempt and passed immediately once URL-encoded.)*
- **Unverified / NOT VERIFIED checks:**
  1. **Live Gemini end-to-end evaluation** (reasoning, clarification, tool-argument accuracy across the 40 intents with real Gemini tokens & cost) — no API key locally.
  2. **Live production `Refresh Status` click-through on a pre-existing owned order** — blocked by read-only rule (zero prod orders created).
  3. **Live production mutating MCP ordering flow** (`add_to_cart → preview_order → place_order → track_order → cancel_order`) — intentionally not executed on production to avoid creating real orders; verified in isolated local tests.
  4. **In-browser Playwright tests for Sign In / Register happy paths, cart quantity edit/replace, and page-refresh persistence.**
  5. **Concurrent PostgreSQL double-add cart race test** (`add_cart_item` lacks `FOR UPDATE`).
  6. **OAuth 2.0 discovery** (`/.well-known/oauth-*` not implemented).

---

## 16. Competition Rubric Score Estimate (Conservative & Evidence-Based)

| Area | Max | Est. Score | Evidence & Uncertainty |
|---|---:|---:|---|
| **Auth and data model** | 10 | **9–10** | Strong: Argon2id, SHA-256 token hashes, isolation, revocation, verified live flat `POST /api/eval/token`. Minor risk: no eval-user cleanup job. |
| **Commerce API** | 15 | **13–14** | Strong: filters, Haversine ETA, closed-restaurant block, lifecycle, Decimal totals. Minor risk: city-center fallback & no `FOR UPDATE` on `cart.py`. |
| **MCP server** | 20 | **18–19** | Strong: exact 8 tools, typed input/output schemas, live Streamable HTTP `/mcp`, `401` on missing/bad/revoked tokens. Minor risk: no OAuth discovery. |
| **Agent quality** | 20 | **14–17** | **Highest uncertainty:** Deterministic orchestration, separate-turn confirmation, and Gemini 3.5 `thought_signature` handling are solid, **but** no live-Gemini 40-intent eval was run and prose chunks post-loop. |
| **Guardrails** | 15 | **14–15** | Strong: 17/17 independent matrix + `0` violations across `40+30` evals + fail-closed logic. Minor risk: boolean-only Jain dataset flag. |
| **Evals** | 10 | **8–9** | Strong: all 40 original intents + 30 adversarial scenarios in README with honest mock labeling. Minor risk: evaluators often award the final 1–2 pts for live-LLM eval runs. |
| **Engineering** | 10 | **9–10** | Strong: 102 pytest, Playwright E2E, security headers, rate limiting, clean docs, live Render/Vercel deployment. Minor risk: in-memory rate limit & missing Vercel CSP/XFO. |
| **Bonus** | +30 | **0–2** | Partial G1/G3 only; 0 of 4 bonus features built. |
| **Total (excl. bonus)** | **100** | **~85–94 / 100** | **No ranking guaranteed.** Final walkthrough (50% of overall score) is decisive. |

---

## 17. Prioritized Recommendations

1. **P0 — Run one controlled live-Gemini smoke/eval pass (before submission):** Use a low-cap quota (e.g., 10–15 unique original intents, especially #1, #2, #3, #4, #5, #6, #10, #12, #13) and record exact observed pass rate, latency, and token cost honestly alongside the mock results. *(Do not fabricate or inflate!)*
2. **P1 — Manually rehearse one live happy-path + `Refresh Status` check on Vercel** before the demo (warm up Render `/api/health` 2–3 min ahead so free-tier cold start doesn't bite you during the 20-minute walkthrough).
3. **P1 — Prepare crisp walkthrough answers** for the 3 explicit questions (confirmation ID in code, ask vs. act, real debugging failure: `mcp_bridge.py` `ToolError` prefix strip + `POST /api/eval/token` flat payload fix) and disclose the known limitations proactively.
4. **P2 — Optional low-risk hardening (only if time permits):** Add `with_for_update()` on PostgreSQL inside `cart.py::add_cart_item`, add browser security headers in `frontend/next.config.*`, and remove unused empty `eval/` directory.
5. **P3 — Only consider Hinglish bonus** *after* P0–P1 are complete and tested; do **not** attempt group ordering or WebSockets before the deadline.
