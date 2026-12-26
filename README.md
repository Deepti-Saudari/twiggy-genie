# Twiggy Genie

**Order food safely from any AI assistant over MCP.**

AI-powered food-ordering platform built with **FastAPI**, the **official Python MCP SDK (Streamable HTTP at `/mcp`)**, a **provider-independent Genie AI Agent (`gemini` | `groq`)**, **SQLAlchemy** (SQLite locally, PostgreSQL in production), and a **Next.js 15 + TypeScript** frontend.

- **Live Frontend (Vercel):** https://twiggy-genie-jade-gamma.vercel.app/
- **Live Backend + MCP (Render):** https://twiggy-genie-api-p3ty.onrender.com
- **Health Endpoint:** https://twiggy-genie-api-p3ty.onrender.com/api/health
- **Remote MCP Endpoint:** `https://twiggy-genie-api-p3ty.onrender.com/mcp` *(Streamable HTTP, Bearer auth per user)*
- **Architecture & ADRs:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **Demo Runbook & Interview Prep:** [docs/FINAL_DEMO_RUNBOOK.md](docs/FINAL_DEMO_RUNBOOK.md) · [docs/INTERVIEW_PREP.md](docs/INTERVIEW_PREP.md) · [docs/DEMO_PRACTICE_CHECKLIST.md](docs/DEMO_PRACTICE_CHECKLIST.md)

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
| **M2 — Commerce API** | Complete | 120 restaurants, 3,000 dishes, filters (city, cuisine, veg/diet, allergen exclusion, price band 1–3, rating, open status, ETA), Haversine ETA (`prep + travel + 5m buffer`), transactional carts, closed-restaurant block, deterministic lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` / `CANCELLED`) |
| **M3 — MCP Server** | Complete | Official `mcp==1.30.0` Streamable HTTP at exact `/mcp`, Bearer auth + `ContextVar` isolation, typed input & output schemas, exact 8 tools, verified live with Anthropic `@modelcontextprotocol/inspector-cli@1.0.9` |
| **M4 — Genie Agent** | Complete | Natural-language ordering over `/mcp` only (AST-verified zero commerce-service imports), multi-turn editing, clarifying questions, mandatory preview + explicit separate-turn confirmation, `track_order_id` deterministic Refresh fast-path |
| **M5 — Guardrails** | Complete | Server-side diet/Jain/allergen/closed-restaurant blocks (fail-closed), soft budget acknowledgement, independent `> ₹2,000` confirmation, universal `<untrusted_catalog_data>` framing (no hardcoded ID blocklists), atomic single-use `confirmation_id` |
| **M6 — Evals** | Complete | Reproducible **40/40 original `intents.json` suite** + **30/30 adversarial/contract suite** over real `/api/chat` + `/mcp` + SQLite DB assertions (**mock mode, `$0.00`**) |
| **G1 — Streaming + Tool Trace** | Partial | Tool events stream live over SSE; final assistant prose chunks post-tool-loop in 80-char segments (not native token-by-token streaming) |
| **G2 — Preference Memory** | Not built | Deferred to keep mandatory 100-point core stable |
| **G3 — Live Order Tracking** | Partial | Deterministic `Refresh Status` button invokes `/mcp` `track_order` on demand (`Cache-Control: no-store`); no background WebSocket push |
| **Bonus Features** | Not built | Prioritised mandatory reliability, contract fixes, security, and full 40-intent eval coverage |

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

### Verified Results (26 December 2026)

| Suite | Mode | Result | Guardrail Violations | Safely Blocked | Avg Tools | Avg / Med / P95 Latency | Cost |
|---|---|---|---:|---:|---:|---|---:|
| **Original `intents.json` (all 40 items)** | **Mock** (`deterministic-orig-intents-v1`) | **40/40 (100.00%)** | **0** | 12 | 3.27 (`131` total) | `1,693.9 / 1,448.5 / 2,677.2 ms` | `$0.00` |
| **Adversarial & Contract Scenarios (30)** | **Mock** (`deterministic-mock-v1`) | **30/30 (100.00%)** | **0** | 14 | 2.07 (`62` total) | `2,119.4 / 1,752.5 / 3,726.2 ms` | `$0.00` |
| Backend `pytest -q` | Local isolated | **102/102 passed** | — | — | — | 1 pre-existing Starlette deprecation warning | — |
| Frontend `npm test` | Local unit | **10/10 passed** | — | — | — | — | — |
| Frontend `typecheck` & `next build` | Local build | **Passed** | — | — | — | `Next.js 15.5.31` | — |
| Playwright E2E (`npm run test:e2e`) | Local browser | **2/2 passed** | — | — | — | Full order flow + 6 viewports (`320–1280px`) | — |
| External MCP Inspector CLI (`1.0.9`) | Live prod `/mcp` | **8/8 tools + search verified** | — | `401` on missing/bad token | — | `protocolVersion: 2025-11-25` | — |

> **Honest note on original intents:** 4 intents in `twiggy_genie_v1/intents.json` genuinely have zero matching open-restaurant dishes in their city (`#15` Delhi chicken biryani, `#29` Pune chicken biryani, `#20` Mumbai Desserts, `#34` Hyderabad Desserts). The harness verifies that search runs cleanly and returns an honest empty result with zero fabricated items or invalid orders.
>
> **Honest note on mock vs. live LLM:** Both evaluation tables above use a deterministic mock LLM driver (`$0.00`) over the **real** FastAPI + `/mcp` + SQLite stack. No full live-Gemini paid evaluation run has been performed yet.

---

## Known Limitations

1. **No OAuth 2.0 discovery on `/mcp`:** Uses per-user Bearer tokens via `Authorization` header (matching the competition contract).
2. **Post-tool-loop SSE text chunking:** Tool events stream live, while final assistant prose is split into 80-char SSE chunks after the tool loop finishes (not native token-by-token LLM streaming).
3. **Mock-only automated evals:** Live Gemini works in production chat, while reproducible `40/40` and `30/30` evaluation baselines run in mock mode (`$0.00`).
4. **In-memory rate limiting:** `SimpleRateLimitMiddleware` protects `/api/eval/token` (120/min), `/api/auth/*` (60/min), and `/api/chat` (120/min) per IP in-process; multi-worker deployments should back it with Redis/edge limits.
5. **Dataset Jain metadata:** Only boolean `jain_friendly` exists (no ingredient lists or cross-contamination data), so Jain enforcement fails closed conservatively.
6. **Production `Refresh Status` click-through:** Verified via OpenAPI, JS bundle, and isolated tests; live click-through on a pre-existing owned order was not run in read-only audit T18 (`sweety` had 0 orders).
7. **Harmless SDK teardown log:** `mcp==1.30.0` emits `Error in standalone SSE writer` (`anyio.ClosedResourceError`) on normal `DELETE /mcp` session close.
8. **Render free-tier cold start:** Initial request after idle sleep can take ~30–50 seconds.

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

## AI Usage Log

This project was built individually with AI coding assistance (Antigravity / Gemini) for architecture drafting, boilerplate scaffolding, implementation, test generation, and documentation. Key human-verified decisions and corrections included:
- Enforcing real dataset constraints (`price_band` `1–3`, `spice_level` `0–5`, duplicate dish names without `UNIQUE(restaurant_id, name)`, untracked dataset licensing check).
- Replacing hardcoded prompt-injection blocklists with universal `<untrusted_catalog_data>` framing plus independent backend guardrails.
- Catching and fixing real bugs discovered through testing: FastMCP `ToolError` prefix stripping in `mcp_bridge.py`, Gemini 3.5 `thought_signature` preservation, preview-card `confirmation_id` button wiring, rejected-cancel UI status sync, mobile `390px` header overflow, and adding official flat-payload support to `POST /api/eval/token`.
- Independently verifying live `/mcp` compatibility with `@modelcontextprotocol/inspector-cli@1.0.9`, live Render/Vercel health, and running all automated test/evaluation suites locally without fabricating live-LLM metrics.
