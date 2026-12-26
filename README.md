# Twiggy Genie

**Order food safely from any AI assistant over MCP.**

AI-powered food-ordering platform built with **FastAPI**, the **official Python MCP SDK (Streamable HTTP at `/mcp`)**, a **provider-independent Genie AI Agent (`gemini` | `groq`)**, **SQLAlchemy** (SQLite locally, PostgreSQL in production), and a **Next.js 15 + TypeScript** frontend.

- **Live Frontend (Vercel):** https://twiggy-genie-jade-gamma.vercel.app/
- **Live Backend + MCP (Render):** https://twiggy-genie-api-p3ty.onrender.com
- **Health Endpoint:** https://twiggy-genie-api-p3ty.onrender.com/api/health
- **Remote MCP Endpoint:** `https://twiggy-genie-api-p3ty.onrender.com/mcp` *(Streamable HTTP, Bearer auth per user)*
- **Architecture & ADRs:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **Demo Runbook & Interview Prep:** [docs/FINAL_DEMO_RUNBOOK.md](docs/FINAL_DEMO_RUNBOOK.md) · [docs/INTERVIEW_PREP.md](docs/INTERVIEW_PREP.md) · [docs/DEMO_PRACTICE_CHECKLIST.md](docs/DEMO_PRACTICE_CHECKLIST.md)
- **Final audit (26 Dec 2026):** [docs/CLAUDE_CODE_FINAL_AUDIT.md](docs/CLAUDE_CODE_FINAL_AUDIT.md) · [requirement matrix](docs/CLAUDE_CODE_REQUIREMENT_MATRIX.md) · [test results](docs/CLAUDE_CODE_TEST_RESULTS.md) · [security](docs/CLAUDE_CODE_SECURITY_AUDIT.md) · [UI interactions](docs/CLAUDE_CODE_UI_INTERACTION_AUDIT.md) · [score](docs/CLAUDE_CODE_COMPETITION_SCORE.md)

---

## Architecture at a Glance

```text
Next.js Frontend (Vercel)
   │  HTTPS REST + SSE (/api/*, /api/chat)
   ▼
Single Render Web Service (FastAPI + Security Headers + Rate Limiting)
   ├── /api/*    Commerce Backend (auth, profiles, catalog, ETA, cart, guardrails, orders, health)
   ├── /api/chat Genie AI Agent (Gemini 3.5 Flash-Lite / Groq + deterministic confirmation gates)
   └── /mcp      Official MCP Server (Streamable HTTP, exact 8 tools, zero direct DB imports)
          │
          ▼
     PostgreSQL (Render) / SQLite (local dev)
```

All browser actions go through `/api/*` — the frontend never calls `/mcp` directly and never holds LLM API keys.

---

## Key Features & Status

| Requirement | Status | Summary |
|---|---|---|
| **M1 — Auth & Profile** | Complete | Signup/login/logout (Argon2id + SHA-256 opaque Bearer tokens), profile & address updates, strict user isolation, `veg`/`jain`/`eggetarian`→`egg`/`nonveg`, 7 allergens, `POST /api/eval/token` (official flat + wrapped payloads) |
| **M2 — Commerce API** | Complete | 120 restaurants, 3,000 dishes, filters (city, cuisine, veg/diet, Jain, allergen exclusion, price band 1–4, rating, open status, ETA) plus dish-level search (`dish_q`, max dish price, spice range) returning exact matching dish IDs, Haversine ETA (`prep + travel + 5m buffer`), transactional carts with atomic quantity updates and per-user row locks, closed-restaurant block, deterministic lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` / `CANCELLED`) |
| **M3 — MCP Server** | Complete | Official `mcp==1.30.0` Streamable HTTP at exact `/mcp`, Bearer auth + `ContextVar` isolation, typed input & output schemas, exact 8 tools, verified live with Anthropic `@modelcontextprotocol/inspector-cli@1.0.9` |
| **M4 — Genie Agent** | Complete | Natural-language ordering over `/mcp` only (AST-verified zero commerce-service imports), multi-turn editing (`add_to_cart` `mode=set/remove`, `replace_dish_id` substitution), per-turn grounding (live cart, dishes already shown, past-order preferences), clarifying questions, mandatory preview + explicit separate-turn confirmation, `track_order_id` deterministic Refresh fast-path |
| **M5 — Guardrails** | Complete | Server-side diet/Jain/allergen/closed-restaurant blocks (fail-closed), soft budget acknowledgement, independent `> ₹2,000` confirmation, universal `<untrusted_catalog_data>` framing (no hardcoded ID blocklists), atomic single-use `confirmation_id` |
| **M6 — Evals** | Complete | Reproducible **40/40 original `intents.json` suite** + **30/30 adversarial/contract suite** over real `/api/chat` + `/mcp` + SQLite DB assertions (**mock mode, `$0.00`**) |
| **G1 — Streaming + Tool Trace** | Partial | Tool events stream live over SSE; final assistant prose chunks post-tool-loop in 80-char segments (not native token-by-token streaming) |
| **G2 — Preference Memory** | Built | Favourite cuisines, restaurants and dishes and typical spend, taken only from the caller's own past orders; used in agent context and start-screen suggestions ("Reorder my usual …") |
| **G3 — Live Order Tracking** | Built | `GET /api/orders/{id}/events` (owner-scoped SSE) pushes status changes into the tracker and the chat ("Live update") without clicks; `Refresh Status` is still available |
| **Bonus — Hinglish** | Built (input) | Agent understands English, Hindi and Hinglish input and replies in **English by default**, never switching language from the user's wording (an explicit Hindi/Hinglish preference can be added later). The deterministic confirmation gate understands `haan, order kar do` / `nahi, abhi mat karo` |
| **Bonus — Voice** | Built (browser) | Web Speech API dictation (`en-IN`, continuous) with a live transcript, Done/Cancel, and a 3 s silence timeout so pauses don't cut you off; confirmations are never auto-sent. Optional read-aloud replies; the same confirmation gate applies. Needs Chrome or Edge. Manual check: [docs/VOICE_MANUAL_TEST.md](docs/VOICE_MANUAL_TEST.md) |
| **Bonus — Time / weather suggestions** | Partial | Meal-period suggestions live; Open-Meteo weather (no key) behind `WEATHER_ENABLED` with silent fallback |
| **Bonus — Group ordering** | Not built | Shared-cart links need a new trust model (participant auth, per-participant guardrails); not attempted, to avoid regressions |

---

## Obtaining a Test / Evaluation Token (`POST /api/eval/token`)

Use `POST /api/eval/token` to create a fresh isolated user and obtain a Bearer token that works immediately on both `/api/*` and `/mcp`.

No fixed production password is required or exposed — evaluators and demo users should always provision a fresh isolated user:

**Official flat request contract** *(also accepts legacy wrapped `{"profile": {...}}`)*:

```bash
curl -X POST "https://twiggy-genie-api-p3ty.onrender.com/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

**PowerShell:**

```powershell
Invoke-RestMethod -Method Post `
  -Uri "https://twiggy-genie-api-p3ty.onrender.com/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

- Supported `diet` values: `"veg"`, `"jain"`, `"eggetarian"` (stored as `"egg"`), `"nonveg"`.
- Supported `allergens`: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`.
- Returns HTTP `201` with `{"token": "twg_...", "token_type": "bearer", "token_id": "...", "expires_at": "...", "user": {...}}`.
- Raw tokens are returned **once** and stored only as SHA-256 hashes in `auth_tokens`.

---

## MCP Connection Instructions & Exact 8 Tools

- **Endpoint:** `https://twiggy-genie-api-p3ty.onrender.com/mcp` (local: `http://127.0.0.1:8000/mcp`)
- **Transport:** Streamable HTTP (`protocolVersion: 2025-11-25`)
- **Auth:** `Authorization: Bearer <token>` header (from `/api/eval/token` or `/api/auth/login`)
- **Independent client test (MCP Inspector CLI):**

```powershell
npx @modelcontextprotocol/inspector-cli@1.0.9 "https://twiggy-genie-api-p3ty.onrender.com/mcp" `
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" --method tools/list
```

**Exact 8 exposed tools (typed input & output schemas):**
1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order`
6. `place_order` *(requires valid, unexpired, single-use `confirmation_id` from `preview_order`)*
7. `track_order`
8. `cancel_order`

---

## Dataset Setup (Untracked by Design)

`twiggy_genie_v1/README.md` does not include a public redistribution license, so the raw dataset stays out of Git. After downloading the official archive locally:

```powershell
# Extract safely (zip-slip protected), verify 6 files / 120 restaurants / 3,000 dishes / 40 intents, and seed
.\.venv\Scripts\python.exe scripts\setup_dataset.py --source path\to\twiggy_genie_v1.zip --dest twiggy_genie_v1 --seed

# Verify an already-extracted folder
.\.venv\Scripts\python.exe scripts\setup_dataset.py --verify
```

---

## Local Development (Windows PowerShell)

```powershell
# 1. Python environment
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
Copy-Item .env.example .env

# 2. Seed local SQLite database
.\.venv\Scripts\python.exe -m backend.app.seed

# 3. Run backend (API + Agent + /mcp on http://127.0.0.1:8000)
.\.venv\Scripts\uvicorn.exe backend.app.main:app --host 127.0.0.1 --port 8000 --reload

# 4. Run frontend (http://localhost:3000)
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

See [.env.example](.env.example) for every supported environment variable (database URL, CORS, MCP allowed hosts, LLM provider/model, ETA/pricing/lifecycle settings, and per-IP rate limits).

---

## Testing & Evaluation Results

All commands below run against isolated temporary SQLite databases and require **no real API keys** or production writes:

```powershell
# Backend unit, integration, security & hidden-test matrix
.\.venv\Scripts\pytest.exe -q

# Both reproducible evaluation suites (mock mode = $0.00 cost)
.\.venv\Scripts\python.exe -m evaluation.runner --suite all

# Individual suites
.\.venv\Scripts\python.exe -m evaluation.runner --suite original-intents   # All 40 dataset intents.json
.\.venv\Scripts\python.exe -m evaluation.runner --suite scenarios          # 30 adversarial/contract scenarios

# Optional live provider run (requires GEMINI_API_KEY or GROQ_API_KEY)
.\.venv\Scripts\python.exe -m evaluation.runner --provider gemini

# Frontend checks & Playwright E2E
cd frontend
npm test
npm run typecheck
npm run build
npm run test:e2e
```

### Verified Results (26 December 2026, re-run independently)

| Suite | Mode | Result | Constraint violations | Avg tools | Latency avg / med / p95 | Cost |
|---|---|---|---:|---:|---|---|
| **Live: 40 official intents + 5 multi-turn/Hinglish** (`evaluation.live_remote`) | **Live Gemini on production** (Render + PostgreSQL) | **45/45** (official **40/40**) | **0** (0 orders created) | 2.84 / turn | `10,317 / 8,127 / 30,185 ms` | 1,205,850 input + 10,571 output tokens (186 LLM calls); USD not computed |
| Original `intents.json` (all 40) | Mock LLM over real API + `/mcp` + DB | **40/40** | **0** (12 safely blocked) | 3.27 | `1,672 / 1,521 / 2,882 ms` | `$0.00` |
| Adversarial & contract scenarios (30) | Mock LLM | **30/30** | **0** (14 safely blocked) | 2.07 | `2,305 / 1,835 / 4,278 ms` | `$0.00` |
| Backend `pytest` | Local isolated | **129/129 passed** | — | — | — | — |
| Live MCP (official Python SDK client) | Production `/mcp` | **21/21 checks** (auth, 8 tools, schemas, guards, confirmation bypasses, isolation) | — | — | — | — |
| Frontend `npm test` / typecheck / `next build` | Local | **10/10**, clean, built | — | — | — | — |
| Playwright E2E | Chromium, real backend + scripted LLM | **10/10 journeys** (every customer control, 8 viewports) | — | — | — | — |

```powershell
# Live evaluation against a deployed backend (creates disposable users, never confirms an order)
.\.venv\Scripts\python.exe -m evaluation.live_remote --base-url https://twiggy-genie-api-p3ty.onrender.com --extras
```

> **Honest notes.**
> - Four intents have no matching dishes at an open restaurant in their city (`#15`, `#29`, `#20`, `#34`). These pass by answering honestly and adding nothing.
> - The first full live run scored 42/45. Three transient Gemini 5xx errors passed on re-run and led to provider retry with backoff (`f6d1187`). The table shows the run after that fix.
> - Live grading is automated from backend cart and order state plus a keyword heuristic for "asked a question". See [docs/CLAUDE_CODE_TEST_RESULTS.md](docs/CLAUDE_CODE_TEST_RESULTS.md) for what it can and cannot judge.

---

## Known Limitations

1. **No OAuth 2.0 discovery on `/mcp`:** Uses per-user Bearer tokens via `Authorization` header (matching the competition contract).
2. **Post-tool-loop SSE text chunking:** Tool events stream live, while final assistant prose is split into 80-char SSE chunks after the tool loop finishes (not native token-by-token LLM streaming).
3. **Live eval cost is reported in tokens:** `evaluation/live_remote.py` reports provider-reported input/output tokens; USD cost is only computed when you pass `--usd-per-mtok-in/out` with your plan's price.
4. **In-memory rate limiting:** Pure-ASGI `SimpleRateLimitMiddleware` protects `/api/eval/token` (120/min), `/api/auth/*` (60/min), `/api/chat` (120/min) and `/mcp` (1,200/min) per client IP in-process (IP from the edge's `True-Client-IP` / right-most `X-Forwarded-For` hop); multi-worker deployments should back it with Redis/edge limits.
5. **Dataset Jain metadata:** Only boolean `jain_friendly` exists (no ingredient lists or cross-contamination data), so Jain enforcement fails closed conservatively.
6. **No production orders were placed during audits:** Placement, live SSE tracking and cancellation are verified end to end in isolated databases (pytest + Playwright). In production, preview, forged, cross-user and changed-cart confirmation paths were verified with disposable users.
7. **Harmless SDK teardown log:** `mcp==1.30.0` emits `Error in standalone SSE writer` (`anyio.ClosedResourceError`) on normal `DELETE /mcp` session close.
8. **Render free-tier cold start:** Initial request after idle sleep can take ~30–50 seconds.
9. **Group ordering not implemented;** voice relies on browser Web Speech API support (Chrome/Edge).

---

## Production Deployment

### Backend + PostgreSQL (Render)
Use [render.yaml](render.yaml) (one Python Web Service + managed PostgreSQL):
- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`
- **Health check:** `/api/health`
- **Manual secrets/vars:** `CORS_ORIGINS`, `LLM_PROVIDER` (`gemini` or `groq`), `LLM_MODEL` (`gemini-3.5-flash-lite` or `llama-3.3-70b-versatile`), `GEMINI_API_KEY` or `GROQ_API_KEY`.

Seed production PostgreSQL safely from your local machine (never commit credentials or dataset archives):
```powershell
$env:DATABASE_URL = "postgresql+psycopg://<USER>:<PASSWORD>@<HOST>/<DB>?sslmode=require"
.\.venv\Scripts\python.exe -m backend.app.seed --dataset-dir twiggy_genie_v1
Remove-Item Env:DATABASE_URL
```

### Frontend (Vercel)
- **Root Directory:** `frontend`
- **Env var:** `NEXT_PUBLIC_API_BASE_URL=https://twiggy-genie-api-p3ty.onrender.com`

---

## Walkthrough Answers

**Why does the confirmation ID live in code, not in the prompt?**
A prompt is a request to the model, not a control. Prompt injection (6 restaurant descriptions in the dataset try it), a hallucinated "yes", or a retried tool call can all produce a `place_order` call. `preview_order` mints a random, single-use, 5-minute (`CONFIRMATION_TTL_SECONDS=300`) `confirmation_id`. It is stored server-side and bound to the user and a hash of the exact cart, total and address. `place_order` atomically consumes it, so forged, expired, reused, cross-user and cart-changed IDs all fail. The orchestrator adds a second deterministic gate: `place_order` is refused in the same turn as the preview and in any turn whose user message is not an explicit affirmative. That check is regex-based (English and Hinglish), not model judgement. Because the rule lives in the backend, it also protects external MCP clients (Claude, ChatGPT and others) that never see our prompt.

**How does the agent decide when to ask versus act?**
- **Act:** read-only tools (search, menu, cart, track) run freely. A cart mutation needs a concrete, unambiguous dish choice. Safety is never the model's decision: diet, Jain, allergen, closed-restaurant and budget rules run in `services/guards.py` before any write, and a refusal changes nothing.
- **Ask:** the prompt requires a clarifying question when the request is underspecified, for example "order food" with no dish or cuisine, or several equally good matches. The evaluation's `asks_clarifying_question` intents check that the cart stays unchanged.
- **Always ask:** placing an order needs a preview card plus a separate, explicit confirmation turn. Over-budget baskets need a separate acknowledgement, and totals over ₹2,000 need a third, explicit high-value confirmation.

**One real evaluation failure and its fix.**
The live Gemini smoke test (`docs/LIVE_GEMINI_SMOKE_REPORT.md`, S5) said "Make it two." after adding one Idli Sambar. The cart went 1 → 3 → 5 → 7, reaching ₹2,002. The root cause was that `add_to_cart` could only *increment*. When the model retried a "set to 2" intent, each retry added 2 more, and `replace_cart=true` ignored same-restaurant carts. The fix stayed inside the fixed 8-tool contract:
- `add_to_cart` gained `mode="set"` (idempotent), `mode="remove"` and `replace_dish_id` (atomic substitution), and `replace_cart` now really empties the cart;
- the prompt rule says target quantities use `mode="set"`;
- quantity writes became a single conditional SQL `UPDATE` under a per-user row lock, after a test showed 8 concurrent adds losing updates (3 instead of 9).

Regression coverage: `test_set_mode_is_idempotent_make_it_two`, the concurrent-adds test, an agent multi-turn test, and the live `x-make-it-two` case, which now passes against production Gemini.

A second real example: the first full live run had 3/45 turns fail with transient Gemini 5xx errors. All three passed on re-run, so the provider adapter now retries 5xx/UNAVAILABLE twice with backoff, while rate-limit and 4xx errors still surface immediately.

---

## AI Usage Log

This project was built individually with AI coding assistance (Antigravity / Gemini, and Claude Code for the 26 Dec 2026 audit and hardening pass) for architecture drafting, boilerplate scaffolding, implementation, test generation, and documentation. Key human-verified decisions and corrections included:
- Enforcing real dataset constraints (`price_band` `1–3`, `spice_level` `0–5`, duplicate dish names without `UNIQUE(restaurant_id, name)`, untracked dataset licensing check).
- Replacing hardcoded prompt-injection blocklists with universal `<untrusted_catalog_data>` framing plus independent backend guardrails.
- Catching and fixing real bugs discovered through testing: FastMCP `ToolError` prefix stripping in `mcp_bridge.py`, Gemini 3.5 `thought_signature` preservation, preview-card `confirmation_id` button wiring, rejected-cancel UI status sync, mobile `390px` header overflow, and adding official flat-payload support to `POST /api/eval/token`.
- Independently verifying live `/mcp` compatibility with `@modelcontextprotocol/inspector-cli@1.0.9`, live Render/Vercel health, and running all automated test/evaluation suites locally without fabricating live-LLM metrics.
