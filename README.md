# Twiggy Genie

AI-powered food-ordering platform built with **FastAPI**, the **official Python MCP SDK (Streamable HTTP at `/mcp`)**, a **provider-independent Genie AI Agent (`gemini` | `groq`)**, **SQLAlchemy** (SQLite locally, PostgreSQL in production), and a **Next.js + TypeScript** frontend.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design, database schema, MCP tool contracts, security model, and ADRs.

---

## Architecture at a Glance

```text
Next.js Frontend (Vercel)
   │  HTTPS REST + SSE (/api/*, /api/chat)
   ▼
Single Render Web Service (FastAPI)
   ├── /api/*    Commerce Backend (auth, catalog, cart, guardrails, orders, health)
   ├── /api/chat Genie AI Agent (Gemini / Groq + confirmation/safety gates)
   └── /mcp      Official MCP Server (Streamable HTTP, exact 8 tools)
          │
          ▼
     PostgreSQL (Render) / SQLite (local dev)
```

All browser actions go through `/api/*` — the frontend never calls `/mcp` directly and never holds LLM API keys.

---

## Dataset Setup (Untracked by Design)

`twiggy_genie_v1/README.md` does not include a public redistribution license, so the raw dataset stays out of Git. After downloading the official archive locally:

```powershell
# Extract safely, verify 6 files / 120 restaurants / 3,000 dishes / 40 intents, and seed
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

---

## Testing & Evaluation

```powershell
# Backend unit & integration tests (isolated temporary DBs)
.\.venv\Scripts\pytest.exe -v

# 30-scenario end-to-end evaluation harness (mock = zero API cost)
.\.venv\Scripts\python.exe -m evaluation.runner

# Optional live evaluation (requires GEMINI_API_KEY or GROQ_API_KEY)
.\.venv\Scripts\python.exe -m evaluation.runner --provider gemini
.\.venv\Scripts\python.exe -m evaluation.runner --provider groq

# Frontend checks & Playwright E2E
cd frontend
npm test
npm run typecheck
npm run build
npm run test:e2e
```

---

## Production Deployment

### 1. Backend + PostgreSQL (Render)
Use the included [render.yaml](render.yaml) Blueprint (or create one PostgreSQL DB + one Python Web Service manually):

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`
- **Health check path:** `/api/health`
- **Environment variables to enter manually in Render Dashboard:**
  - `CORS_ORIGINS` = `https://<your-vercel-app>.vercel.app` (no trailing slash)
  - `LLM_PROVIDER` = `gemini` or `groq`
  - `LLM_MODEL` = `gemini-3.5-flash-lite` (for Gemini) or `llama-3.3-70b-versatile` (for Groq)
  - `GEMINI_API_KEY` *or* `GROQ_API_KEY` (only the selected provider)
  - `MCP_ALLOWED_HOSTS` = leave empty unless using a custom domain (`RENDER_EXTERNAL_HOSTNAME` is auto-added)

> `APP_ENV=production` refuses to boot on SQLite unless `ALLOW_SQLITE_IN_PRODUCTION=true` is explicitly set. `BACKEND_BASE_URL` and `MCP_ENDPOINT_URL` automatically track Render's runtime `$PORT` loopback when not overridden.

### 2. Seed Production PostgreSQL Safely (From Your Local Machine)
Never commit the dataset archive or add a public upload endpoint. Using the **External Database URL** from Render Dashboard (do **not** paste or commit it into any file):

```powershell
# PowerShell session-only env var (cleared when terminal closes)
$env:DATABASE_URL = "postgresql+psycopg://<USER>:<PASSWORD>@<HOST>/<DB>?sslmode=require"
.\.venv\Scripts\python.exe -m backend.app.seed --dataset-dir twiggy_genie_v1
Remove-Item Env:DATABASE_URL
```

Verify counts by hitting `https://<your-render-app>.onrender.com/api/health` — expect:
- `"database_backend": "postgresql"`
- `"catalog": { "restaurants": 120, "dishes": 3000 }`

(And the seeder summary prints `allergens: total: 7` and `dish_allergens: total: 3133`.)

### 3. Frontend (Vercel)
- **Root Directory:** `frontend`
- **Framework Preset:** Next.js (auto-detected)
- **Build Command:** `npm run build`
- **Environment Variable:** `NEXT_PUBLIC_API_BASE_URL` = `https://<your-render-app>.onrender.com` (no trailing slash)

After Vercel gives you the live `https://*.vercel.app` URL, paste it into Render's `CORS_ORIGINS` and trigger a redeploy if needed.

### 4. MCP Endpoint Verification
Endpoint: `https://<your-render-app>.onrender.com/mcp` (Streamable HTTP, Bearer auth per user).
Expect exactly 8 tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
