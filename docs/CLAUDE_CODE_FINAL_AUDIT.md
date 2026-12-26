# Twiggy Genie — Final Engineering Audit (Claude Code, 26 Dec 2026)

Repository: `main` on `origin` (`Deepti-Saudari/twiggy-genie`). Starting point: `9641320`, clean and in sync with origin. Ending point: the HEAD that includes this file, pushed.

Production: Render backend (PostgreSQL, Gemini) and Vercel frontend, auto-deployed from `main`. The deployed backend was confirmed to run the new code (new routes respond, live checks pass). GitHub Actions CI is green on `3c67965`.

Companion reports:
- [Requirement matrix](CLAUDE_CODE_REQUIREMENT_MATRIX.md)
- [Test results](CLAUDE_CODE_TEST_RESULTS.md)
- [UI interaction audit](CLAUDE_CODE_UI_INTERACTION_AUDIT.md)
- [Security audit](CLAUDE_CODE_SECURITY_AUDIT.md)
- [Competition score](CLAUDE_CODE_COMPETITION_SCORE.md)

## A. Executive verdict

**READY WITH DOCUMENTED LIMITATIONS.**

Every mandatory requirement was reproduced. The main exception is production order placement, which was deliberately not exercised because it would create a real order; it is proven end to end in isolated databases. The live Gemini agent passed **45/45** cases on production (all 40 official intents plus 5 multi-turn and Hinglish journeys) with **0 constraint violations and 0 unconfirmed orders**.

## B. Requirement matrix

See [CLAUDE_CODE_REQUIREMENT_MATRIX.md](CLAUDE_CODE_REQUIREMENT_MATRIX.md). Every M1–M6 row is PASS except:
- live production order placement (NOT VERIFIED by mandate);
- G1 prose streaming (PARTIAL);
- live-eval USD cost (reported as tokens).

## C. Test evidence

| Suite | Result |
|---|---|
| Backend `pytest` | **129 passed**, 0 failed, 0 skipped |
| Mock evaluation: 40 original intents / 30 adversarial | **40/40**, **30/30**, 0 violations |
| **Live Gemini evaluation (production)** | **45/45**, 0 violations, 2.84 tools/turn, latency mean/median/p95 10.3 / 8.1 / 30.2 s, 1.21 M input / 10.6 k output tokens |
| Live MCP with the official SDK client | **21/21** checks |
| Playwright (Chromium) | **10/10** journeys |
| Frontend unit / typecheck / build | 10/10, clean, built |
| GitHub Actions CI | Success |

Exact commands and per-check tables are in [CLAUDE_CODE_TEST_RESULTS.md](CLAUDE_CODE_TEST_RESULTS.md).

## D. Frontend interaction inventory

See [CLAUDE_CODE_UI_INTERACTION_AUDIT.md](CLAUDE_CODE_UI_INTERACTION_AUDIT.md). Every meaningful control was clicked in a browser.

Defects found and fixed:
- the cart had no quantity controls;
- cart Refresh went through the LLM;
- cancel was a single click;
- "Demo" wording on the auth screen;
- start prompts were static;
- tracking was refresh-only.

The layout was verified at 8 viewports from 320 to 1920 px.

## E. Security findings

See [CLAUDE_CODE_SECURITY_AUDIT.md](CLAUDE_CODE_SECURITY_AUDIT.md). Fixed:
- **High:** cart lost-update race;
- **High:** non-idempotent "make it two";
- **Medium:** spoofable `X-Forwarded-For` rate-limit key;
- **Medium:** no `/mcp` rate limit;
- **Low:** streaming middleware cancel-scope errors;
- **Low:** missing frontend security headers and HSTS;
- **Info:** one-click cancel.

Each fix has a regression test.

## F. AI agent evaluation: live separated from mock

| Run | Provider | Result | Notes |
|---|---|---|---|
| Mock 40 intents | Scripted LLM (deterministic) | 40/40 | Exercises the real API, `/mcp` and DB; not a measure of model quality |
| Mock 30 scenarios | Scripted LLM | 30/30 | Adversarial and contract scenarios |
| Live run 1 | **Gemini, production** | 42/45 | 3 transient Gemini 5xx `PROVIDER_ERROR`s; 0 violations |
| Live run 2 (after the retry fix) | **Gemini, production** | **45/45** | 0 violations; official 40/40, multi-turn 3/3 (make-it-two, swap less spicy, decline after preview), Hinglish 2/2 |

The live-Gemini smoke failure S5 from the earlier report (`docs/LIVE_GEMINI_SMOKE_REPORT.md`: "Make it two" growing to 7) now passes live.

## G. Bonus status

| Feature | Status |
|---|---|
| Voice ordering | **Implemented**: browser speech in and out. Tested with the speech API mocked; real microphone not verified |
| Hinglish | **Implemented and verified live** |
| Group ordering | **Not implemented** |
| Time / weather suggestions | **Partial**: meal-period suggestions live; weather implemented and tested but inactive in production (env flag) |
| G1 streaming + tool trace | **Partial**: tool events live, prose chunked after the loop |
| G2 preference memory | **Implemented** (tested locally; production needs order history) |
| G3 live tracking push | **Implemented** (SSE; browser-tested locally; production ownership check verified) |

## H. Competition score

- **Verified:** about **90 / 100 + ~14.5 bonus**.
- **Potential:** about **98 / 100 + ~21 bonus**.

Rationale and lost points are in [CLAUDE_CODE_COMPETITION_SCORE.md](CLAUDE_CODE_COMPETITION_SCORE.md). Neither number guarantees a Top-10 placing.

## I. Changes made (commits on `main`)

| Commit | Change |
|---|---|
| `410a603` | **fix(commerce):** `add_to_cart` `mode=set/remove`, `replace_dish_id`; true `replace_cart`; atomic SQL quantity updates + per-user row lock; dish-level search (`dish_q`, `max_dish_price`, spice range, `jain_only`, `top_matching_dishes`); price band 1–4 |
| `6a27993` | **feat(agent):** per-turn context (live cart, dishes already shown, G2 preferences, meal period, weather); prompt rules; Hinglish confirmation gate; token usage in SSE `done` |
| `63bd227` | **feat(api):** `GET /api/orders/{id}/events` (G3 SSE), `GET /api/suggestions`; pure-ASGI security headers and rate limiter, `/mcp` bucket, HSTS, safe client IP |
| `b902780` | **feat(frontend):** cart stepper/remove/clear/refresh, voice in/out, live tracking in chat, cancel confirmation, contextual suggestions, customer copy, focus styles, CSP and security headers; 6 new Playwright journeys |
| `1b12dcb` | **test(eval):** `evaluation/live_remote.py`, a live harness for deployed stacks |
| `24d1d9d` | **test(e2e):** budget and high-value gates, Change Order, Stop, Dismiss, conversation history |
| `f6d1187` | **fix(agent):** retry transient LLM 5xx errors (found by the live eval) |
| `7db3957` | **docs(architecture)** |
| `85948c5` | **ci:** GitHub Actions (frontend typecheck/test/build; backend compile + MCP contract) |
| `3c67965` | **docs:** README results and walkthrough answers, audit reports, live evidence |

No database schema migration was needed. No production data was modified beyond disposable evaluation users, whose carts were cleared and tokens revoked. No secrets appear in the diff (scanned before each commit).

## J. Remaining risks

1. **Latency:** p95 is about 30 s per live turn on Gemini, worse on a Render cold start (30–50 s). A judge may perceive slowness.
2. **Provider variance:** live results depend on Gemini behaviour and quota. Transient 5xx errors are now retried, but a 429 storm would still surface as an error.
3. **No production order placed during audits.** If the production order path had an environment-specific fault (for example a PostgreSQL-only issue), it would not have been caught here. Mitigations: the same code runs in CI and locally on SQLite; the row-lock and IntegrityError paths are written for PostgreSQL semantics.
4. **Weather inactive in production** until `WEATHER_ENABLED=true` is set on the Render service.
5. **Voice depends on browser support** (Chrome/Edge). Firefox has no Web Speech recognition, and the mic button hides itself there.
6. **Untracked artifacts in the working copy:** the dataset (`twiggy_genie_v1/`, deliberately not redistributed) and two earlier audit reports (`docs/INDEPENDENT_QA_AUDIT.md`, `docs/LIVE_GEMINI_SMOKE_REPORT.md`). These were left untouched and uncommitted. Commit the two reports if you want them public.
7. **Group ordering absent:** a listed bonus.

## K. Final submission recommendation

**Submit.** The mandatory core is verified locally and in production, the agent is verified live on Gemini, and the remaining gaps are honestly documented in the README.

Before the deadline, if possible:
- set `WEATHER_ENABLED=true` on Render;
- do one manual voice check in Chrome;
- warm the Render service shortly before judging to avoid a cold start.
