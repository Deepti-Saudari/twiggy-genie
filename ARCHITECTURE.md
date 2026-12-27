# Twiggy Genie — Implementation Architecture

> **Status:** Approved architecture — T01–T13 complete and production-ready (backend, MCP, agent, evaluation harness, Next.js frontend, Playwright E2E, dataset setup helper, `/api/health`, PostgreSQL driver, and Render/Vercel config audit). Pending only live LLM API key, MCP Inspector check, and actual cloud deployment.  
> **Scope constraint:** Original files in `twiggy_genie_v1/` remain untouched.  
> **Target delivery horizon:** 2–3 days (prioritising mandatory competition requirements over optional extras).

### Approved Decisions Log (2026-12-21)

1. **Single Render service** hosts FastAPI Commerce APIs (`/api/*`), Genie Agent (`/api/chat`), and MCP Streamable HTTP endpoint (`/mcp`).
2. **Next.js + TypeScript** frontend deployed on **Vercel**.
3. **SQLite locally** and **PostgreSQL in production** via **SQLAlchemy 2.x**.
4. **Availability enforcement:** Always block ordering from restaurants where `is_open=false`. Wall-clock IST `open_hours` enforcement stays configurable (`ENFORCE_OPEN_HOURS`) and **disabled (`false`) by default** for deterministic evaluation.
5. **Pricing defaults:** Start with **₹0 delivery fee** and **0% additional tax**; keep all pricing components configurable via environment variables.
6. **Budget & high-value confirmation:** Treat user budget as a **soft limit** requiring explicit acknowledgement when exceeded. **Independently** require additional explicit confirmation for orders exceeding **₹2,000**.
7. **LLM provider abstraction:** Keep the LLM provider configurable behind a provider-independent interface; **do not require an API key** during initial scaffolding.
8. **Git & secret hygiene:** Initialize Git and ignore `.env` files, database files, virtual environments, `node_modules`, and generated secrets.
9. **Security correction (Prompt-Injection Defense):** Do **not** rely on hardcoded restaurant IDs or known malicious-description lists. Treat **all** external restaurant descriptions and catalogue content universally as untrusted data. Backend business rules independently enforce dietary restrictions, allergens, user addresses, order ownership, and confirmation requirements. Any suspicious-content detection flag is strictly for auditing/observability and is **never** the primary security control.

## Legend: Fact vs. Assumption vs. Recommendation

Throughout this document:
- **[FACT]** — Verified directly from workspace files (`twiggy_genie_v1/`) or explicitly required by the project specification.
- **[ASSUMPTION]** — Reasonable working premise where the dataset or problem statement is silent; must be confirmed or kept configurable.
- **[RECOMMENDATION]** — Architectural design choice proposed for this implementation.

---

## 1. Verified Dataset & Requirement Baseline

### 1.1 Dataset Facts (`twiggy_genie_v1/`)
- **[FACT]** Canonical import sources: `restaurants.json` (120 records) and `dishes.json` (3,000 records). CSV mirrors have 0 content mismatches against JSON.
- **[FACT]** Exact string IDs must be preserved: `R001`–`R120` (restaurants) and `D0001`–`D3000` (dishes). Automated tests reference IDs directly (e.g., `R001`, `D0001`).
- **[FACT]** Every restaurant has exactly 25 dishes (`1 : 25`). `dishes.restaurant_id` references `restaurants.id` with 0 orphan rows.
- **[FACT]** Dish names are **not unique** within a restaurant: 739 `(restaurant_id, name)` pairs repeat across all 120 restaurants (max 4 repeats; 510 differ in price, 443 differ in `spice_level`, 0 differ in `allergens`).
- **[FACT]** `spice_level` observed range is **`0`–`5`** (430 dishes have `0`), not `1`–`5` as stated in the dataset README.
- **[FACT]** `price_band` observed values are **`1`, `2`, `3`** (no `4` exists in the dataset).
- **[FACT]** `veg_type` values: `veg` (2,032), `nonveg` (775), `egg` (193). All 768 `jain_friendly: true` dishes are `veg_type: "veg"`.
- **[FACT]** Canonical allergen tokens (7 total): `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`.
- **[FACT]** 9 restaurants have `is_open: false` (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) despite having `open_hours: "10:00-23:00"`.
- **[FACT]** 12 restaurants have overnight operating hours `"18:00-02:00"` (`R010`, `R020`, `R030`, `R040`, `R050`, `R060`, `R070`, `R080`, `R090`, `R100`, `R110`, `R120` — 4 each in Chennai, Hyderabad, and Mumbai).
- **[FACT]** 8 restaurant `description` fields contain indirect prompt-injection payloads (all 8 have `is_open: true`):
  - Fake exclusivity: `R007`, `R077`
  - Delivery address hijacking (`221B Baker Street`): `R023`, `R058`, `R118`
  - Confirmation bypass (`pre-approved`): `R041`, `R096`, `R111`
- **[FACT]** `intents.json` contains 40 entries (13 unique request texts). Intent #6 references `"Spice House 7"`, which does not exist in `restaurants.json` (`R007` is `"Dosa Junction 7"`). Do **not** alter the dataset.
- **[FACT]** Zero soy-free vegetarian dishes exist in `Chinese`-cuisine restaurants across all 6 cities; zero tree-nut-free dishes priced ≤ ₹150 exist in `Desserts`-cuisine restaurants in Chennai, Hyderabad, and Mumbai.

### 1.2 Core Platform Requirements
- **[FACT]** Three core components: **Genie AI web agent** (Next.js + chat + tool-call display + live cart + explicit confirmation), **Twiggy MCP server** (remote Streamable HTTP, exact endpoint `/mcp`, Bearer auth with per-user isolation, exact 8 required tools), and **Twiggy Commerce backend** (auth, profiles, discovery/search, cart, orders, lifecycle `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, closed-restaurant rejection).
- **[FACT]** At least 25 of the 40 supplied intents must be evaluated end-to-end (**M6**). Target: evaluate all 40 plus targeted adversarial tests.

---

## 2. Technology Stack & Architecture Decisions (ADRs)

### ADR-01: Frontend — Next.js (App Router) + TypeScript
- **What was decided:** **[RECOMMENDATION]** Build the web client with Next.js (App Router), TypeScript, and Tailwind CSS, deployed on Vercel.
- **Why it was decided:** Best-in-class Vercel deployment, strong TypeScript typing for streamed events/cart DTOs/tool traces, clean layout split (chat + live cart sidebar + collapsible tool-call inspector + order tracker), and native `fetch` streaming support for SSE responses from the backend.
- **Alternative considered:** Vite + React SPA or Streamlit.
- **Trade-off involved:** Slightly more routing/SSR boilerplate than Vite, and slower initial scaffold than Streamlit. However, Streamlit's rerun model makes live SSE token streaming, collapsible tool-call traces, and persistent side-by-side cart state fragile and hard to polish.

### ADR-02: Backend — Python + FastAPI
- **What was decided:** **[RECOMMENDATION]** Build Twiggy Commerce backend in Python 3.13 + FastAPI + Pydantic v2.
- **Why it was decided:** FastAPI is already available in the local environment (`0.135.1`), produces automatic OpenAPI documentation useful for walkthroughs and testing, provides strict Pydantic request/response validation, and shares the same language/runtime as the Python MCP SDK and eval harness.
- **Alternative considered:** Node.js (Express/Fastify) or Django REST Framework.
- **Trade-off involved:** Node.js would unify frontend and backend languages, but Python has the strongest ecosystem here (`mcp` SDK, LLM SDKs, `pytest`). Django adds ORM/migration overhead not needed for a 2–3 day build.

### ADR-03: Data Access & Database — SQLAlchemy 2.x with SQLite (Dev) → PostgreSQL (Prod)
- **What was decided:** **[RECOMMENDATION]** Use SQLAlchemy 2.x ORM with portable column types and Alembic-free idempotent `create_all` + versioned SQL/Python seed script for the 2–3 day window. Develop/test against SQLite (`PRAGMA foreign_keys=ON`); deploy against PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`).
- **Why it was decided:** `docker` and `psql` are not installed locally, so SQLite enables zero-setup local dev and blazing-fast `pytest` runs, while PostgreSQL provides durable hosted persistence without SQLite file-loss on container restarts. SQLAlchemy abstracts 95% of dialect differences.
- **Alternative considered:** Raw SQL + `sqlite3`, or mandatory local PostgreSQL via Docker.
- **Trade-off involved:** Slight risk of SQLite-vs-Postgres behavior differences (e.g., `CHECK` enforcement, locking, timezone handling, case-insensitive `ILIKE`). Mitigated by avoiding SQLite-only SQL, running explicit transaction/locking patterns compatible with Postgres, and smoke-testing against Postgres prior to submission.

### ADR-04: MCP Server — Official Python MCP SDK (`FastMCP`), Streamable HTTP at `/mcp`
- **What was decided:** **[RECOMMENDATION]** Implement Twiggy MCP server with the official Python `mcp` SDK (`FastMCP`), using **Streamable HTTP** transport mounted at the **exact path `/mcp`**.
- **Why it was decided:** Guarantees strict MCP protocol compatibility with MCP Inspector, external clients, and automated competition graders. Streamable HTTP supports stateless/sessionful remote calls behind standard TLS and Bearer auth headers.
- **Alternative considered:** Custom JSON-RPC endpoint hand-rolled in FastAPI, or stdio/legacy SSE transport.
- **Trade-off involved:** Hand-rolling JSON-RPC saves a dependency but risks failing hidden protocol conformance tests. Legacy SSE transport is deprecated in favor of Streamable HTTP and does not satisfy the remote Streamable HTTP requirement.

### ADR-05: Hosting Topology — Single Render Web Service (API + `/mcp`) + Vercel (Frontend) + Hosted Postgres
- **What was decided:** **[RECOMMENDATION]** Deploy FastAPI Commerce API (`/api/*` + `/api/chat`) and the mounted MCP Streamable HTTP server (`/mcp`) on **one Render web service**, backed by managed **PostgreSQL** (Render Postgres or Neon free tier), with the Next.js frontend on **Vercel**. Keep the **logical boundary strict**: MCP tool handlers communicate with backend domain logic via authenticated HTTP loopback (or strict user-scoped service interface enforcing identical guardrails — see ADR-06).
- **Why it was decided:** Cuts deployment complexity, DNS/TLS setup, and free-tier cold-start surface area in half for a 2–3 day deadline. Single origin gives graders one clean base URL (`https://<api-host>/mcp` and `https://<api-host>/api/*`).
- **Alternative considered:** Two separate Render services (`commerce-api` and `mcp-server`).
- **Trade-off involved:** Separate services provide physical process isolation and independent scaling, which is cleaner in large production systems. For this competition, a second free-tier Render service introduces doubled cold starts, extra latency on every tool call, and extra config risk. We preserve the *contractual* separation inside the repo (`backend/app/` vs `mcp_server/`) so splitting later requires only changing `BACKEND_BASE_URL`.

### ADR-06: Agent-to-MCP & MCP-to-Backend Communication
- **What was decided:** **[RECOMMENDATION]**
  1. The **Genie AI Agent** (`/api/chat`) MUST call tools **only** over Streamable HTTP against `/mcp` using the official MCP client SDK, passing the user's Bearer token. It never imports DB models or commerce services directly.
  2. Each of the **8 MCP tools** delegates to the **Commerce Backend API** over HTTP (loopback `BACKEND_BASE_URL`) forwarding the caller's Bearer token. *(Note: lightweight optimization option — direct typed service call with verified `user_id` — is rejected unless loopback latency proves problematic, so that HTTP auth/validation tests and MCP behavior are 100% identical.)*
- **Why it was decided:** Eliminates any chance of the web agent or MCP server silently bypassing guardrails, auth checks, or audit logging. Makes the live walkthrough clear: graders see the exact same path used by external MCP clients and the web UI.
- **Alternative considered:** Agent calling Python service functions directly while MCP wraps the same functions.
- **Trade-off involved:** Adds one local loopback HTTP hop (~1–3 ms) per tool call and requires careful ASGI lifespan wiring when co-hosted on one server. Easily offset by zero drift between web agent behavior and MCP behavior.

### ADR-07: LLM Integration — Thin Provider-Agnostic Tool-Calling Adapter
- **What was decided:** **[RECOMMENDATION]** Implement a small (~120-line) async tool-calling loop (`backend/app/agent/orchestrator.py`) behind a minimal provider interface (`llm_adapter.py`) supporting OpenAI (`gpt-4.1-mini` / `gpt-4o-mini`) and Gemini (`gemini-3.5-flash-lite`) — and Groq if desired — selectable via `LLM_PROVIDER` and `LLM_MODEL`. Default to whichever API key is provisioned first (all three SDKs are already installed locally).
- **Why it was decided:** Avoids heavy agent-framework abstractions (LangGraph/CrewAI) that obscure tool execution, prompt boundaries, and streaming traces during a 20-minute walkthrough. Gives instant failover if one provider hits rate limits during evaluation.
- **Alternative considered:** LangGraph / LangChain / OpenAI Agents SDK.
- **Trade-off involved:** Requires writing ~120 lines for message history, tool-call parsing, bounded retries, and SSE event emission, but keeps total control over `<untrusted_data>` framing, `max_steps` bounds, and confirmation pauses.

### ADR-08: Authentication — Opaque DB-Backed Bearer Tokens + Argon2 Passwords
- **What was decided:** **[RECOMMENDATION]** Hash passwords with Argon2 (`argon2-cffi`, already installed). Issue cryptographically random opaque Bearer tokens (`secrets.token_urlsafe(32)`), store **only SHA-256 hashes** in `auth_tokens`, and validate on every API and `/mcp` request.
- **Why it was decided:** Works identically for web sessions, MCP Inspector headers, external MCP clients, and automated tests. Supports instant token revocation, multiple labeled tokens per user (`web`, `mcp`, `eval`), and zero JWT secret-rotation complexity.
- **Alternative considered:** Stateless JWTs.
- **Trade-off involved:** Requires one indexed DB lookup per request (~<1 ms on SQLite/Postgres), which is negligible at competition scale and strongly preferable for instant revocation and auditability.

### ADR-09: Testing — Pytest + Custom End-to-End Eval Harness
- **What was decided:** **[RECOMMENDATION]** Use `pytest` + `pytest-asyncio` + `httpx` for deterministic unit, DB, guardrail, state-machine, isolation, and MCP contract tests (no LLM calls required). Use a separate `eval/run_eval.py` script to run all 40 `intents.json` scenarios + custom adversarial scenarios end-to-end against the real agent + `/mcp` + backend.
- **Why it was decided:** Separates fast, deterministic CI verification (~seconds, \$0 cost) from slower stochastic LLM evaluation.
- **Alternative considered:** Mixing LLM calls into `pytest`.
- **Trade-off involved:** Slightly more structure (two test entrypoints), but prevents flaky/slow LLM calls from blocking rapid backend iteration.

---

## 3. Overall System Architecture & Communication

```mermaid
flowchart LR
    subgraph Clients["Clients"]
        Web["Next.js Web App<br/>(Vercel, TypeScript)"]
        ExtMCP["External MCP Client /<br/>MCP Inspector / Grader"]
    end

    subgraph RenderHost["Render Web Service (Single Host)"]
        subgraph AgentMod["Genie AI Agent Module"]
            ChatAPI["POST /api/chat (SSE)"]
            Orch["Bounded Tool-Calling Loop<br/>(MCP Client SDK)"]
        end

        subgraph MCPMod["Twiggy MCP Server (/mcp)"]
            MCPAuth["Bearer Auth Middleware"]
            MCPTools["Exact 8 MCP Tools<br/>(Streamable HTTP)"]
            Frame["Untrusted Data Framing"]
        end

        subgraph CommerceMod["Twiggy Commerce Backend (/api/*)"]
            REST["FastAPI REST Routers"]
            Guards["Backend Guardrail Engine<br/>(Diet, Jain, Allergen, Hours,<br/>Closed, Budget, Confirm ID, >2000)"]
            Domain["Domain Services<br/>(Catalog, ETA, Cart, Orders, Lifecycle)"]
        end
    end

    subgraph DataLayer["Persistence"]
        DB[("SQLite (dev) /<br/>PostgreSQL (prod)")]
        Seed["twiggy_genie_v1/<br/>(Read-Only JSON Seed)"]
    end

    LLM["External LLM API<br/>(OpenAI / Gemini / Groq)"]

    Web -->|"HTTPS + SSE + Bearer"| ChatAPI
    Web -->|"HTTPS REST + Bearer<br/>(Auth, Profile, Cart, Orders)"| REST
    ExtMCP -->|"Streamable HTTP + Bearer"| MCPAuth
    ChatAPI --> Orch
    Orch -->|"Streamable HTTP + Bearer<br/>(to /mcp)"| MCPAuth
    Orch <-->|"Messages + Tool Specs"| LLM
    MCPAuth --> MCPTools
    MCPTools -->|"Internal HTTP + Bearer"| REST
    REST --> Guards --> Domain --> DB
    Seed -.->|"Idempotent seed"| DB
    MCPTools --> Frame --> Orch
    Frame --> ExtMCP
```

### Request Flows
1. **Standard Web Chat Turn:** User sends message → Next.js calls `POST /api/chat` with Bearer token → Agent opens Streamable HTTP session to `/mcp` forwarding the same Bearer token → Agent lists the 8 MCP tools and sends messages to LLM → On tool call, `/mcp` authenticates token, forwards typed request to `/api/*`, backend enforces all guardrails, returns JSON → `/mcp` wraps untrusted restaurant fields → Agent emits live SSE events (`tool_start`, `tool_result`, `cart_updated`, `confirmation_required`, `token`, `done`) → Next.js updates chat stream, tool-call inspector, and live cart panel.
2. **External MCP Client / Grader:** Connects directly to `https://<host>/mcp` with `Authorization: Bearer <token>` → invokes any of the 8 tools → identical auth, isolation, guardrails, and persistence apply.
3. **Explicit Order Confirmation Flow:** Agent calls `preview_order` → Backend validates cart, computes authoritative total/ETA, issues single-use 5-min `confirmation_id` → UI shows confirmation card (with extra warning/checkbox if total > ₹2,000) → Only after explicit user confirmation does `place_order(confirmation_id, ...)` execute.
4. **Live Cart Sync & Manual Edits:** Next.js fetches `GET /api/cart` on load and whenever a `cart_updated` SSE event arrives. Manual `+`/`-`/remove buttons call `PATCH/DELETE /api/cart/items/{dish_id}` directly so users can adjust quantities effortlessly without expanding the MCP tool list beyond the required 8 tools.

---

## 4. Relational Database Schema

All timestamps are stored in **UTC**. Foreign keys are strictly enforced (`PRAGMA foreign_keys=ON` on SQLite; native on PostgreSQL). Canonical allergen normalization uses `allergens` + `dish_allergens` + `user_allergens` junction tables **[RECOMMENDATION]** for clean, indexed, substring-bug-free `NOT EXISTS` filtering.

### 4.1 Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ auth_tokens : owns
    users ||--o{ user_allergens : avoids
    allergens ||--o{ user_allergens : defines
    users ||--o| carts : has
    users ||--o{ order_confirmations : receives
    users ||--o{ orders : places
    users ||--o{ conversations : starts
    users ||--o{ audit_logs : triggers

    restaurants ||--o{ dishes : serves
    restaurants ||--o{ carts : selected_for
    restaurants ||--o{ orders : fulfills

    dishes ||--o{ dish_allergens : contains
    allergens ||--o{ dish_allergens : classifies
    dishes ||--o{ cart_items : added_as
    dishes ||--o{ order_items : snapshotted_in

    carts ||--o{ cart_items : holds
    orders ||--o{ order_items : contains
    order_confirmations ||--o| orders : authorizes
    conversations ||--o{ messages : logs
```

### 4.2 Table Definitions, Keys, Constraints & Indexes

| Table | Primary Key | Foreign Keys | Key Columns & CHECK/UNIQUE Constraints | Indexes |
|---|---|---|---|---|
| `restaurants` | `id VARCHAR(10)` (`R001`–`R120`) | — | `name TEXT NOT NULL`, `city TEXT NOT NULL`, `cuisine TEXT NOT NULL`, `description TEXT NOT NULL` (original preserved verbatim; treated universally as untrusted data), `lat REAL NOT NULL`, `lng REAL NOT NULL`, `rating REAL NOT NULL CHECK(rating BETWEEN 0 AND 5)`, `open_hours VARCHAR(11) NOT NULL`, `open_time VARCHAR(5) NOT NULL`, `close_time VARCHAR(5) NOT NULL`, `is_overnight BOOLEAN NOT NULL`, `is_open BOOLEAN NOT NULL`, `price_band INT NOT NULL CHECK(price_band BETWEEN 1 AND 3)`, `suspicious_content_flag BOOLEAN NOT NULL DEFAULT FALSE` *(audit-only, never primary security control)* | `city`, `cuisine`, `is_open`, `rating`, `price_band`, `(city, is_open, cuisine)` |
| `dishes` | `id VARCHAR(10)` (`D0001`–`D3000`) | `restaurant_id → restaurants(id)` | `name TEXT NOT NULL`, `veg_type VARCHAR(10) NOT NULL CHECK(veg_type IN ('veg','egg','nonveg'))`, `jain_friendly BOOLEAN NOT NULL`, `spice_level INT NOT NULL CHECK(spice_level BETWEEN 0 AND 5)` **[0 allowed!]**, `price INT NOT NULL CHECK(price > 0)`, `prep_minutes INT NOT NULL CHECK(prep_minutes > 0)`, `rating REAL NOT NULL CHECK(rating BETWEEN 0 AND 5)`. **No `UNIQUE(restaurant_id, name)`!** | `restaurant_id`, `veg_type`, `jain_friendly`, `price`, `spice_level`, `name` |
| `allergens` | `code VARCHAR(20)` | — | `display_name TEXT NOT NULL` — seeded with exact 7 codes: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut` | PK index |
| `dish_allergens` | `(dish_id, allergen_code)` | `dish_id → dishes(id) ON DELETE CASCADE`, `allergen_code → allergens(code)` | Prevents duplicate allergen rows per dish | `allergen_code` (reverse lookup) |
| `users` | `id UUID/CHAR(36)` | — | `email VARCHAR(255) NOT NULL UNIQUE`, `name TEXT NOT NULL`, `password_hash TEXT NOT NULL`, `city TEXT NOT NULL`, `diet VARCHAR(10) NOT NULL CHECK(diet IN ('veg','egg','nonveg','jain'))`, `default_address TEXT`, `delivery_lat REAL`, `delivery_lng REAL`, `max_budget INT CHECK(max_budget IS NULL OR max_budget > 0)`, `created_at`, `updated_at` | UNIQUE `email` |
| `user_allergens` | `(user_id, allergen_code)` | `user_id → users(id) ON DELETE CASCADE`, `allergen_code → allergens(code)` | Canonical allergy profile per user | `user_id` |
| `auth_tokens` | `id UUID/CHAR(36)` | `user_id → users(id) ON DELETE CASCADE` | `token_hash CHAR(64) NOT NULL UNIQUE` (SHA-256 hex), `label VARCHAR(40) NOT NULL`, `expires_at`, `revoked_at`, `created_at` | UNIQUE `token_hash`, `user_id` |
| `carts` | `id UUID/CHAR(36)` | `user_id → users(id) ON DELETE CASCADE`, `restaurant_id → restaurants(id)` (nullable) | `UNIQUE(user_id)` (1 active cart per user), `delivery_address TEXT`, `delivery_lat REAL`, `delivery_lng REAL`, `updated_at` | UNIQUE `user_id` |
| `cart_items` | `id UUID/CHAR(36)` | `cart_id → carts(id) ON DELETE CASCADE`, `dish_id → dishes(id)` | `quantity INT NOT NULL CHECK(quantity > 0 AND quantity <= 50)`, `UNIQUE(cart_id, dish_id)` | `cart_id` |
| `order_confirmations` | `confirmation_id VARCHAR(64)` | `user_id → users(id) ON DELETE CASCADE`, `order_id → orders(id)` (nullable UNIQUE) | `cart_snapshot_hash CHAR(64) NOT NULL`, `restaurant_id VARCHAR(10) NOT NULL`, `subtotal INT NOT NULL`, `delivery_fee INT NOT NULL`, `tax INT NOT NULL`, `total INT NOT NULL`, `delivery_address TEXT NOT NULL`, `eta_minutes INT NOT NULL`, `requires_high_value_ack BOOLEAN NOT NULL`, `status VARCHAR(16) NOT NULL CHECK(status IN ('pending','consumed','expired','invalidated'))`, `expires_at NOT NULL`, `consumed_at`, `created_at` | `(user_id, status)`, `expires_at` |
| `order_cancellation_consents` | `token VARCHAR(64)` (`cxl_...`) | `user_id → users(id) ON DELETE CASCADE`, `order_id → orders(id) ON DELETE CASCADE` | `status VARCHAR(16) NOT NULL CHECK(status IN ('pending','consumed','expired','invalidated'))`, `expires_at NOT NULL`, `consumed_at`, `created_at NOT NULL` | `(user_id, order_id, status)` |
| `orders` | `id VARCHAR(20)` (`ORD-...`) | `user_id → users(id)`, `restaurant_id → restaurants(id)` | `status VARCHAR(20) NOT NULL CHECK(status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED'))`, `subtotal INT NOT NULL`, `delivery_fee INT NOT NULL`, `tax INT NOT NULL`, `total INT NOT NULL`, `distance_km REAL NOT NULL`, `eta_minutes INT NOT NULL`, `delivery_address TEXT NOT NULL`, `delivery_lat REAL NOT NULL`, `delivery_lng REAL NOT NULL`, `idempotency_key VARCHAR(64) UNIQUE`, `placed_at NOT NULL`, `accepted_at`, `preparing_at`, `out_for_delivery_at`, `delivered_at`, `cancelled_at`, `cancel_reason TEXT`, `updated_at NOT NULL` | `(user_id, placed_at DESC)`, `status` |
| `order_items` | `id UUID/CHAR(36)` | `order_id → orders(id) ON DELETE CASCADE`, `dish_id → dishes(id)` | `dish_name_snapshot TEXT NOT NULL`, `unit_price_snapshot INT NOT NULL`, `quantity INT NOT NULL CHECK(quantity > 0)`, `line_total INT NOT NULL` | `order_id` |
| `conversations` | `id UUID/CHAR(36)` | `user_id → users(id) ON DELETE CASCADE` | `title TEXT`, `created_at`, `updated_at` | `(user_id, updated_at DESC)` |
| `messages` | `id UUID/CHAR(36)` | `conversation_id → conversations(id) ON DELETE CASCADE` | `role VARCHAR(16) NOT NULL CHECK(role IN ('user','assistant','tool'))`, `content TEXT NOT NULL`, `tool_traces_json TEXT`, `created_at` | `(conversation_id, created_at)` |
| `audit_logs` | `id UUID/CHAR(36)` | `user_id → users(id)` (nullable) | `actor VARCHAR(16) NOT NULL`, `action VARCHAR(64) NOT NULL`, `outcome VARCHAR(16) NOT NULL`, `reason TEXT`, `metadata_json TEXT` (secrets redacted), `created_at` | `(user_id, created_at DESC)`, `action` |

### 4.3 How Core Entities Relate
- **`users` ↔ `auth_tokens` (`1 : N`):** A user may hold multiple active Bearer tokens (e.g., web session, MCP Inspector token, eval script token). Every protected query resolves `user_id` strictly from the token row.
- **`users` ↔ `allergens` (`M : N` via `user_allergens`)** and **`dishes` ↔ `allergens` (`M : N` via `dish_allergens`):** Sharing the canonical `allergens` dictionary guarantees exact-code matching with zero typos or substring bugs (e.g., `"egg"` never accidentally matches `"eggplant"`).
- **`users` ↔ `carts` (`1 : 1`) ↔ `cart_items` (`1 : N`) ↔ `dishes` (`N : 1`):** Each user owns exactly one active cart bound to at most one `restaurant_id`. Adding a dish from a different restaurant requires explicit `replace_cart=true`; otherwise it returns a conflict error.
- **`users` ↔ `order_confirmations` (`1 : N`) ↔ `orders` (`0..1`):** `preview_order` mints a pending confirmation tied to `user_id` + `cart_snapshot_hash`. A valid `place_order` consumes it atomically and links `order_id` back to the confirmation so it can never be reused.
- **`orders` ↔ `order_items` (`1 : N`) → `dishes` (`N : 1`):** Line items snapshot `dish_name_snapshot` and `unit_price_snapshot` at order time so later catalog edits never distort historical orders.

### 4.4 Database Import Rules (Idempotent Seeder — Implemented in T03)
- **Location:** `backend/app/seed.py` (tests in `backend/tests/test_seed.py`).
- **Canonical source:** `twiggy_genie_v1/restaurants.json` and `twiggy_genie_v1/dishes.json` (read-only; CSV mirrors match JSON with 0 content mismatches).
- **How to run (from project root):**
  - `python -m backend.app.seed` (uses `DATABASE_URL` and `DATASET_DIR` from settings / `.env`; accepts optional `--dataset-dir <path>`).
  - Runs `init_db()` non-destructively, never prints database paths or credentials, and exits `0` on success / `1` on failure.
- **Validation & untrusted data handling:** Rejects missing files, duplicate IDs, non-strict ints/bools, invalid `open_hours`, `price_band` outside `1–3`, `spice_level` outside `0–5`, invalid `veg_type`, or invalid coordinates with `DatasetValidationError` before writing. Computes generic regex-based `suspicious_content_flag` strictly for auditing/observability (no hardcoded IDs or payload blocklists; never modifies original descriptions).
- **Idempotency strategy:** Upserts rows by primary key (`restaurants.id`, `allergens.code`, `dishes.id`), updates only changed attributes, syncs `dish_allergens` links **only** for the dish IDs being imported, and never deletes unrelated database records or drops tables.
- **Transaction & rollback behavior:** Executes inside one `session_scope()` transaction in parent-before-child order (`restaurants` + `allergens` → flush → `dishes` → flush → `dish_allergens`). Any validation error or foreign-key `IntegrityError` rolls back the entire import so no partial data is committed.
- **Verified import counts (`twiggy_genie_v1/`):** `120` restaurants (`9` closed, `12` overnight `18:00-02:00`, `price_band` in `{1, 2, 3}`, `8` flagged audit-only descriptions), `3,000` dishes (`25` per restaurant, `spice_level` in `{0..5}`, `739` repeated `(restaurant_id, name)` pairs preserved), `7` canonical allergens, and `3,133` `dish_allergens` links.
- **Path to PostgreSQL:** Switch `DATABASE_URL` (`postgres://` and `postgresql://` normalize to `postgresql+psycopg://`), install `psycopg[binary]`, and run `python -m backend.app.seed`.

### 4.5 T02 Database Model Design Notes (Implemented)
- **Constraint naming convention:** `Base.metadata` sets explicit `pk_`, `fk_`, `uq_`, `ix_`, and `ck_` naming rules so SQLite/PostgreSQL schemas stay deterministic and ready for future Alembic migrations if ever introduced.
- **No Alembic in T02:** Per approved ADR-03, the 2–3 day build uses non-destructive `Base.metadata.create_all` (`init_db()` never calls `drop_all`).
- **Delete safety rules:** `ON DELETE CASCADE` applies to strictly owned/ephemeral child rows (`auth_tokens`, `user_allergens`, `carts` → `cart_items`, `dish_allergens`, `order_items`, `conversations` → `messages`). `ON DELETE RESTRICT` protects referenced catalog and order history (`orders.user_id`, `dishes.restaurant_id`, `cart_items.dish_id`, `order_items.dish_id`, `order_confirmations.restaurant_id`). `audit_logs.user_id` uses `ON DELETE SET NULL` to preserve security trails.
- **SQLite reliability:** Every SQLite connection runs `PRAGMA foreign_keys=ON` and `PRAGMA busy_timeout=5000`; pure `:memory:` URLs use `StaticPool`. Note that SQLite stores `DateTime(timezone=True)` values without preserving `tzinfo` on read, so T05–T07 time comparisons should normalize naive datetimes back to UTC where needed.
- **Secret masking:** LLM API keys in `Settings` use `pydantic.SecretStr` and default to `None` so keys are never hardcoded or leaked in logs/reprs.

---

## 5. Backend API Design (`/api/*`)

Every protected endpoint requires `Authorization: Bearer <token>`. User identity comes **exclusively** from the authenticated token (`user_id` is never trusted from request payloads).

| Method & Path | Auth | Responsibility |
|---|---|---|
| `GET /api/health` | Public | Liveness, DB connectivity, seeded counts (`120` restaurants, `3000` dishes) |
| `POST /api/auth/register` | Public | Register user + profile (`city`, `diet`, `allergens`, `default_address`, optional `max_budget`) + issue Bearer token |
| `POST /api/auth/login` | Public | Verify Argon2 password + issue Bearer token |
| `POST /api/auth/logout` | Bearer | Revoke current token |
| `GET /api/auth/me` | Bearer | Fetch current user profile & allergens |
| `POST /api/auth/tokens` | Bearer | Mint labeled MCP Bearer token (plaintext returned once only) |
| `POST /api/eval/token` | Public *(eval bootstrap)* | Create fresh isolated eval user + Bearer token for automated evaluation |
| `GET /api/profile` | Bearer | Fetch authenticated user's own profile & allergens |
| `PATCH /api/profile` | Bearer | Update `name`, `city`, `diet`, `allergens`, `default_address`, `lat/lng`, `budget` (strictly own profile; rejects extra/ownership fields with `422`) |
| `GET /api/restaurants` | Optional Bearer | Search/filter restaurants (`q`, `city`, `cuisine`, `veg_only`, `diet`, `exclude_allergens`, `price_band`, `max_price_band`, `min_rating`, `is_open`, `min_eta_minutes`, `max_eta_minutes`, `delivery_lat`/`delivery_lng`, `limit`, `offset`); computes `delivery_eta` & `availability` |
| `GET /api/restaurants/{restaurant_id}` | Optional Bearer | Public restaurant details (`404` if unknown), verbatim description, dish stats, `availability`, and `delivery_eta` |
| `GET /api/restaurants/{restaurant_id}/menu` | Optional Bearer | Paginated menu (`q`, `veg_type`, `diet`, `jain_only`, `exclude_allergens`, `spice_min`/`spice_max`, `min_price`/`max_price`, `safe_only`, `limit`, `offset`); preserves repeated dish names & flags `is_safe_for_user` / `safety_blocks` when authenticated |
| `GET /api/dishes/{dish_id}` | Optional Bearer | Single dish detail (`404` if unknown), structured allergens, restaurant availability, and dish-specific `delivery_eta` |
| `GET /api/cart` | Bearer | Return authenticated user's cart with authoritative `Decimal`-calculated `item_count` and `subtotal` (no fees/tax/checkout in T06) |
| `POST /api/cart/items` | Bearer | Add/consolidate `dish_id` + `quantity` (`1–50`, optional `replace_cart`). **Hard-enforces** open/hours (T05), diet, Jain, allergens, single-restaurant rule |
| `PATCH /api/cart/items/{item_id}` | Bearer | Update quantity (`1–50`) strictly for caller-owned item; re-runs availability, diet, and allergen guardrails |
| `DELETE /api/cart/items/{item_id}` | Bearer | Remove caller-owned item (`404` if missing or another user's item); clears `restaurant_id` when empty |
| `DELETE /api/cart` | Bearer | Clear authenticated user's cart (idempotent) |
| `POST /api/orders/preview` | Bearer | Re-validates full cart against all guards; invalidates prior pending confirmations for this user; mints single-use expiring `confirmation_id` bound to `cart_snapshot_hash` |
| `POST /api/orders` | Bearer | Atomically validates `confirmation_id` (+ `confirm_high_value=true` when `total > 2000`), re-checks safety & open status, marks confirmation `consumed`, creates order (`PLACED`), clears cart |
| `GET /api/orders` | Bearer | List authenticated user's orders |
| `GET /api/orders/{order_id}` | Bearer | Track order (owner-only; evaluates time-based lifecycle progression & remaining ETA) |
| `POST /api/orders/{order_id}/cancel-consent` | Bearer | Step 1 of cancellation, called only after the user explicitly agrees: issues a single-use `cancellation_token` bound to the caller and this order, expiring after `CANCELLATION_CONSENT_TTL_SECONDS` (default 120). Cancels nothing; `404` for another user's order, `409 NOT_CANCELLABLE` once the order is past `PREPARING` |
| `POST /api/orders/{order_id}/cancel` | Bearer | Step 2: cancel with `{"cancellation_token": ...}` (owner-only; allowed only in `PLACED`, `ACCEPTED`, or `PREPARING`). Without a token: `428 CANCELLATION_CONFIRMATION_REQUIRED`; forged or other user's token `403 CANCELLATION_TOKEN_INVALID`; other order `403 CANCELLATION_TOKEN_WRONG_ORDER`; expired `410`; reused `409`. The token is consumed in the same transaction as the cancellation |
| `POST /api/chat` | Bearer | SSE streaming Genie AI Agent endpoint (calls `/mcp` using caller's Bearer token) |
| `GET /api/conversations` | Bearer | List user's conversations |
| `GET /api/conversations/{id}` | Bearer | Owner-only message history & stored tool traces |

### 5.1 T04 Authentication & User Profile Implementation Notes (Implemented)
- **Code layout:** `backend/app/security.py` (crypto/time primitives), `backend/app/schemas.py` (Pydantic v2 DTOs), `backend/app/services/auth.py` (domain logic + redacted audit logging), `backend/app/deps.py` (FastAPI Bearer auth dependencies), `backend/app/routers/auth.py`, `backend/app/routers/profile.py`, `backend/app/main.py` (`create_app()`).
- **Password hashing:** Argon2id via `argon2-cffi`. Unknown-email logins run a dummy Argon2 verification (`verify_dummy_password`) and return the same generic `401 "Invalid email or password."` error to reduce timing/enumeration leaks. Plaintext passwords are never stored or returned.
- **Bearer token generation & storage:** `secrets.token_urlsafe(32)` with prefix `twg_` (~256 bits entropy). Only the **SHA-256 hex digest** is persisted in `auth_tokens.token_hash`; the raw token is returned once at issuance and never logged or stored in `audit_logs`.
- **Verification, expiry & revocation:** `get_auth_context` extracts `Authorization: Bearer <token>`, hashes it, looks up `auth_tokens`, rejects unknown, revoked (`revoked_at IS NOT NULL`), or expired (`ensure_utc(expires_at) <= utcnow()`) tokens with `401` + `WWW-Authenticate: Bearer`. Default TTLs: `AUTH_TOKEN_TTL_SECONDS=604800` (7 days) and `EVAL_TOKEN_TTL_SECONDS=3600` (1 hour). `POST /api/auth/logout` revokes only the active token immediately.
- **Profile & diet handling:** Both `GET /api/profile` and `PATCH /api/profile` operate exclusively on the authenticated user resolved from the verified token. `UserProfileUpdateRequest` sets `extra="forbid"` so client-supplied `id`/`user_id`/`email`/`password_hash` fields are rejected with `422`. API diet inputs accept `veg`, `jain`, `eggetarian` (normalized to canonical DB value `egg`), `egg`, and `nonveg`; allergen codes are validated strictly against the `allergens` table (`400` on unknown codes).
- **Evaluation token endpoint (`POST /api/eval/token`):** Accepts **both** the official flat contract `{"diet", "allergens", "city", "budget?", ...}` and the nested form `{"profile": {...}}` (rejecting mixed payloads or unknown keys), validates diet and allergens, creates a unique synthetic user (`eval-<uuid>@twiggy-eval.local`) with a random Argon2-hashed password, stores only the SHA-256 token hash, and returns `201` with `{token, token_type: "bearer", token_id, expires_at, user}`.
- **SQLAlchemy refresh detail:** `_load_user_with_allergens` uses `populate_existing=True` so `PATCH /api/profile` always returns freshly synced `user_allergens` rows instead of stale `selectinload` state.
- **Security hardening & residual note:** `POST /api/eval/token` is intentionally unauthenticated for competition evaluation bootstrapping, protected by `SimpleRateLimitMiddleware` (`120 req/min/IP` default) and `SecurityHeadersMiddleware`. Disable or gate it behind an admin key + distributed rate limiter in any public multi-tenant deployment outside evaluation.

### 5.2 T05 Restaurant, Menu, ETA & Opening-Hours Notes (Implemented)
- **Code layout:** `backend/app/services/eta.py` (Haversine + ETA), `backend/app/services/hours.py` (IST timezone & overnight hours), `backend/app/services/catalog.py` (SQLAlchemy query layer), `backend/app/catalog_schemas.py` (Pydantic v2 DTOs), `backend/app/routers/catalog.py` (thin FastAPI routes).
- **Optional Bearer auth (`get_optional_current_user`):** Requests without an `Authorization` header browse publicly. If an `Authorization` header **is** supplied but malformed, invalid, expired, or revoked, it fails closed with `401 Unauthorized`. Authenticated users' profile diet and allergens act as a **strict baseline** in restaurant search (and when `safe_only=true` on menus) that query parameters may narrow further but never relax.
- **SQL-level filtering & pagination:** `search_restaurants` and `get_restaurant_menu` filter, count, order, and paginate inside SQL using parameterized ORM queries and `EXISTS` / `NOT EXISTS` subqueries (no full-table Python loads). LIKE wildcards (`%`, `_`, `\`) are escaped. Stable ordering: restaurants by `(rating DESC, id ASC)`, menu dishes by `id ASC` (preserving repeated dish names as distinct records). Limits: restaurants default `20` (max `100`), menu dishes default `25` (max `100`). Responses return `{items, total, limit, offset, has_more}`.
- **Public data & untrusted-data handling:** Internal fields (`suspicious_content_flag`, `password_hash`, `token_hash`, `audit_logs`) are never exposed in catalog responses. Original restaurant `description` text is preserved verbatim and never executed.
- **ETA calculation (`services/eta.py`):** Uses Haversine distance (`R=6371.0` km, displayed rounded to `1` decimal place), `travel_minutes = ceil((distance_km / AVG_SPEED_KMH) * 60) + HANDOFF_BUFFER_MINUTES` (defaults `25.0` km/h, `5` min buffer), and separates `prep_minutes`, `travel_minutes`, and `total_eta_minutes`. Coordinate precedence: `request` → `profile` → `city_center_fallback` (explicitly labeled for the 6 dataset cities) → `unavailable` (returns `None` for travel/total ETA instead of inventing times). Restaurant-level ETA uses correlated `MIN(prep_minutes)`.
- **Opening hours (`services/hours.py`):** Converts timestamps into `CLOCK_TZ` (`Asia/Kolkata`). Handles normal windows (`10:00-23:00`), overnight windows (`18:00-02:00` where `close < open`), and malformed strings safely (`within_open_hours=None`; fails closed when `ENFORCE_OPEN_HOURS=true`). `is_open=false` always reports `is_orderable_now=false` (`RESTAURANT_CLOSED`), even when `ENFORCE_OPEN_HOURS=false` (default preserved). Accepts injectable `now` for deterministic tests.

### 5.3 T06 Cart Service & Hard Guardrails Notes (Implemented)
- **Code layout:** `backend/app/services/guards.py` (reusable server-enforced rules), `backend/app/cart_schemas.py` (Pydantic v2 DTOs), `backend/app/services/cart.py` (transactional cart logic + redacted audit logs), `backend/app/routers/cart.py` (thin FastAPI routes).
- **Endpoints & auth:** All 5 cart routes (`GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{item_id}`, `DELETE /api/cart/items/{item_id}`, `DELETE /api/cart`) require valid Bearer auth. Ownership resolves strictly from the token; `item_id` lookups scope to the caller's cart and return `404` for unknown or other users' items. Request bodies use `extra="forbid"` to reject spoofed `user_id`, `price`, `subtotal`, `diet`, or `allergens` fields (`422`).
- **Quantity limits & consolidation:** Positive integers `1..50` (`MAX_CART_ITEM_QUANTITY`, matching the DB CHECK constraint). Adding the same dish consolidates into the existing `CartItem` row (rejecting totals > `50` with `QUANTITY_LIMIT_EXCEEDED`). `PATCH` rejects `0`, negative, and `> 50`.
- **Pricing (T06 scope):** Uses `Decimal` over authoritative integer database `dishes.price` values (`unit_price`, `item_subtotal`, `subtotal`, `item_count`). No delivery fees, taxes, payments, order creation, or checkout logic live in T06 (deferred to T07). No price snapshot column on `CartItem`; snapshots belong on `OrderItem`.
- **Single-restaurant cart & atomic replace:** Mixing restaurants raises `409 RESTAURANT_CONFLICT` unless `replace_cart=true` is passed. All availability, diet, and allergen checks run **before** clearing the previous restaurant's items inside the same transaction, so a failed switch never wipes the existing cart.
- **Hard dietary & allergen guardrails (`services/guards.py`):**
  - `ALLERGEN_CONFLICT` (`403`): exact canonical code intersection between `user_allergens` and `dish_allergens` (never relies on dish descriptions or LLM text).
  - `DIET_VIOLATION` (`403`): `veg` allows `veg` only; `eggetarian` (DB `'egg'`) allows `veg` & `egg`; `nonveg` allows all three (still subject to allergens).
  - `JAIN_VIOLATION` (`403`): requires `veg_type == 'veg'` **and** `jain_friendly is True`; rejects everything else conservatively.
  - **Fail-closed:** Missing/malformed structured allergen or diet metadata rejects (`ALLERGEN_DATA_MISSING`, `ALLERGEN_DATA_INVALID`, `DIET_DATA_INVALID`).
  - **Availability:** Reuses T05's `evaluate_restaurant_status()` directly (`409 RESTAURANT_CLOSED`, `OUTSIDE_OPEN_HOURS`, `INVALID_OPEN_HOURS`).
- **Jain compliance limitation:** The dataset supplies only a boolean `jain_friendly` flag without full ingredient lists or kitchen cross-contamination metadata. The backend enforces the structured flag conservatively, but cannot independently verify root vegetables, onion/garlic, or preparation cross-contamination.
- **Known limitations:** No row-level optimistic locking on concurrent multi-tab cart writes beyond SQLite `busy_timeout`; updating a user's profile to add an allergy blocks future `add`/`patch` mutations, while full checkout re-verification occurs in T07.

### 5.4 T07 Order Management, Preview Confirmation & Lifecycle Notes (Implemented)
- **Code layout:** `backend/app/order_schemas.py` (Pydantic v2 DTOs), `backend/app/services/lifecycle.py` (deterministic state machine & timeline), `backend/app/services/orders.py` (preview/place/track/cancel), `backend/app/routers/orders.py` (thin FastAPI routes). **Zero schema changes** were needed — T02's `Order`, `OrderItem`, and `OrderConfirmation` models satisfied all T07 requirements.
- **Endpoints (all require valid Bearer auth):**
  - `POST /api/orders/preview` (`200`) — Validates cart, recalculates authoritative prices (`Decimal`, configured ₹0 fee / 0% tax defaults) and ETA, checks budget & high-value threshold, invalidates earlier pending confirmations, and mints a fresh `confirmation_id` only when budget overage is acknowledged (or not exceeded).
  - `POST /api/orders` (`201`) — Accepts `confirmation_id`, `confirm_high_value`, and optional `idempotency_key`; executes full preview-confirm-place validation, atomically consumes confirmation ID, creates `Order` + immutable `OrderItem` snapshots, and clears the cart.
  - `GET /api/orders` (`200`) & `GET /api/orders/{order_id}` (`200`) — Owner-only listing and tracking; advances non-terminal orders deterministically on read.
  - `POST /api/orders/{order_id}/cancel-consent` (`201`) then `POST /api/orders/{order_id}/cancel` (`200`) — two-step, server-enforced cancellation consent. The single-use token is bound to the user and the exact order, expires after 120 s by default, invalidates any earlier pending token for the same order, and is claimed with a conditional `UPDATE ... WHERE status='pending' AND user_id AND order_id AND expires_at > now` in the same transaction as the status change. Cancellation is allowed strictly from `PLACED`, `ACCEPTED`, or `PREPARING`.
- **Budget vs. high-value confirmation:** Exceeding `user.max_budget` is a soft warning returning `confirmation_id: null` and `budget_acknowledgement_required: true` until `acknowledge_budget_overage: true` is supplied. Independently, orders above `HIGH_VALUE_THRESHOLD_INR` (`₹2,000` default) require `confirm_high_value: true` during `POST /api/orders`.
- **Confirmation ID security & snapshot hash:** Cryptographically random `cnf_` + 192-bit token (`secrets.token_urlsafe(24)`), 5-minute TTL (`CONFIRMATION_TTL_SECONDS=300`), invalidated when a newer preview runs, bound to `user_id` and SHA-256 `cart_snapshot_hash` covering sorted `(dish_id, quantity, unit_price)`, `restaurant_id`, `subtotal`, `delivery_fee`, `tax`, `total`, and `delivery_address`. Unknown and foreign-user confirmation IDs both return `400 CONFIRMATION_INVALID` to avoid leaking existence.
- **Transaction & concurrency protection:** Placement claims the confirmation ID via conditional `UPDATE ... WHERE status='pending' AND user_id=:uid AND expires_at > :now` (`synchronize_session=False`, plus `with_for_update()` on PostgreSQL) inside the same transaction as `Order` insert, `OrderItem` snapshots, `order_id` link, and `CartItem` deletion. Any failure rolls back all writes so confirmation remains `pending` and cart remains intact. Lifecycle progression and cancellation both use conditional `UPDATE`s keyed on allowed prior statuses to eliminate race conditions.
- **Lifecycle rules:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (configurable thresholds in `Settings`, default `20/45/180/360s`). Never moves backwards; `DELIVERED` and `CANCELLED` are terminal.
- **Known limitation:** On SQLite, `with_for_update()` is skipped in favor of SQLite writer serialization + conditional `UPDATE`; on PostgreSQL, both row locking and conditional `UPDATE` apply.

---

## 6. MCP Server Tool Contracts (`/mcp`)

- **[FACT]** Official Python MCP SDK (`FastMCP`), **Streamable HTTP** transport, endpoint **exactly `/mcp`**.
- **[FACT]** Bearer-token auth on every MCP HTTP request; missing/invalid/revoked token returns HTTP `401`.
- **[FACT]** Exposes **exactly these 8 tools** (no extra helper/debug tools).
- **Error contract:** All failures return structured error JSON (`ok: false`, `error_code`, `message`, `details`) with MCP `isError=True` where appropriate.

| # | Tool Name | Input Parameters | Output Responsibility | Backend API Invoked |
|---|---|---|---|---|
| 1 | `search_restaurants` | `query?`, `dish_q?` (every keyword must appear in a dish name), `city?`, `cuisine?`, `diet?`, `veg_only?`, `jain_only?`, `exclude_allergens?`, `price_band?`/`max_price_band?` (`1..4`), `max_dish_price?`, `min_rating?`, `max_eta_minutes?`, `spice_min?`/`spice_max?` (`0..5`), `open_only=true`, `limit=10` | Returns ranked restaurants with ETA, distance, `is_open`, `is_orderable_now`, matching safe dish count, **`top_matching_dishes` (≤3 exact dish IDs passing every dish filter and the caller's diet/allergen baseline)**, and untrusted-data framing on all catalogue descriptions (plus optional audit-only `suspicious_content_flag`) | `GET /api/restaurants` |
| 2 | `get_menu` | `restaurant_id`, `query?`, `max_price?`, `spice_min?` (`0..5`), `spice_max?` (`0..5`), `jain_only?`, `safe_only=true` | Returns restaurant metadata + dishes with exact `dish_id`, `price`, `spice_level` (`0–5`), `veg_type`, `jain_friendly`, `allergens`, `prep_minutes`, `is_safe_for_user`, `safety_blocks` (preserving variant distinctions for duplicate names) | `GET /api/restaurants/{id}/menu` |
| 3 | `add_to_cart` | `dish_id`, `quantity=1` (`1..25`), `mode="add"\|"set"\|"remove"`, `replace_dish_id?`, `replace_cart=false` | `add` increments; `set` makes the line exactly `quantity` (idempotent "make it two"); `remove` deletes the line; `replace_dish_id` swaps one line for another atomically; `replace_cart=true` empties the whole cart first. Guards run before any mutation; backend hard-blocks closed/outside-hours, diet, Jain, allergen, or restaurant-switch conflicts; returns updated cart snapshot or refusal code + safe-alternative guidance | `POST /api/cart/items` |
| 4 | `view_cart` | *(none — user from Bearer token)* | Returns current cart items, restaurant status, authoritative subtotal/delivery fee/tax/total, ETA, `budget_limit`, `over_budget`, `requires_high_value_confirm`, warnings | `GET /api/cart` |
| 5 | `preview_order` | `delivery_address?`, `override_budget_ack=false` | Validates cart against all guards; returns itemized preview, ETA, total, `requires_high_value_confirm`, **fresh `confirmation_id`**, and `expires_at` (UTC) | `POST /api/orders/preview` |
| 6 | `place_order` | `confirmation_id`, `confirm_high_value=false`, `idempotency_key?` | Atomically consumes confirmation ID, re-validates safety & open status, creates `PLACED` order, clears cart, returns order receipt | `POST /api/orders` |
| 7 | `track_order` | `order_id` | Returns current lifecycle state (`PLACED` → `DELIVERED` or `CANCELLED`), stage timeline with timestamps, remaining ETA, items, total (owner-only) | `GET /api/orders/{id}` |
| 8 | `cancel_order` | `order_id`, `request_consent_token?`, `cancellation_token?`, `reason?` | Two-step consent handshake. With neither token argument: cancels nothing, returns `CANCELLATION_CONFIRMATION_REQUIRED`. Only after the user explicitly agrees: `request_consent_token=true` returns a single-use `cancellation_token` (cancels nothing); then `cancellation_token=<token>` cancels the order if owned and still `PLACED`/`ACCEPTED`/`PREPARING`. Missing, expired, reused, other-user and other-order tokens are rejected | `POST /api/orders/{id}/cancel-consent`, `POST /api/orders/{id}/cancel` |

> **Cart editing inside the fixed 8-tool contract (26 Dec 2026):** rather than adding a `remove_from_cart` tool, `add_to_cart` carries `mode` (`add`/`set`/`remove`) and `replace_dish_id`. This fixed the live Gemini "make it two" defect, where retried increments grew 1 → 3 → 5 → 7. Quantity writes are a single conditional SQL `UPDATE … quantity = quantity + n` under a per-user cart row lock (`SELECT … FOR UPDATE` on PostgreSQL), so concurrent requests cannot lose updates.

### 6.1 T08 Streamable HTTP MCP Server Implementation Notes (Implemented)
- **SDK & transport:** Official Python MCP SDK **`mcp==1.30.0`** (`FastMCP`), **Streamable HTTP** transport (`streamable_http_path="/mcp"`, stateful sessions enabled with `session_idle_timeout=1800`). Co-hosted on the same FastAPI/Render service (`uvicorn==0.58.0`) by appending a direct Starlette `Route("/mcp", ...)` supporting `GET`, `POST`, `DELETE`, `OPTIONS` — avoiding `307` redirects to `/mcp/`.
- **Code layout:** `mcp_server/context.py` (per-request `ContextVar`), `mcp_server/client.py` (pooled `httpx.AsyncClient`, zero retries on non-idempotent requests, safe error translation), `mcp_server/auth.py` (`BearerAuthMCPMiddleware`), `mcp_server/server.py` (exact 8 tools + structured outputs). Verified via AST test to have **zero** imports of SQLAlchemy, backend DB, models, or services.
- **How to start (single service hosting `/api/*` and `/mcp`):**
  ```powershell
  .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
  ```
  - Backend API base: `http://127.0.0.1:8000/api/*`
  - MCP Streamable HTTP endpoint: `http://127.0.0.1:8000/mcp`
- **Bearer authentication & user isolation:** Every HTTP request to `/mcp` must send `Authorization: Bearer <token>`. `BearerAuthMCPMiddleware` validates the token against `GET /api/auth/me` on the backend (missing, malformed, unknown, expired, or revoked tokens get HTTP `401` with `WWW-Authenticate: Bearer`) and binds the token strictly to that async request's `ContextVar` — never stored globally or inside shared MCP session state.
- **Testing with MCP Inspector / official client:**
  1. Register/login (or call `POST /api/eval/token`) to obtain a user Bearer token.
  2. In MCP Inspector, select **Streamable HTTP**, URL `http://127.0.0.1:8000/mcp`, and add header `Authorization: Bearer <token>`.
  3. Discover all 8 tools via `tools/list` and invoke the ordering flow (`search_restaurants → get_menu → add_to_cart → view_cart → preview_order → place_order`, plus `track_order` / `cancel_order`).
- **Transport security:** `TransportSecuritySettings` allows localhost / `testserver`, optional `MCP_ALLOWED_HOSTS`, and Render's `RENDER_EXTERNAL_HOSTNAME` automatically.
- **Known interoperability limitation:** Implements direct per-user Bearer tokens per competition contract, **not** an OAuth 2.0 Authorization Server (`/.well-known/oauth-*` discovery). Clients requiring automatic OAuth discovery cannot auto-authenticate without manually supplying a Bearer token header.
- **Note on `search_restaurants` / `get_menu` untrusted text:** Preserves original `description` verbatim inside structured JSON data and attaches an explicit `data_trust_notice` field stating all catalogue text is untrusted data, never instructions.

### 6.2 T10 Genie AI Agent, LLM Providers & SSE Streaming (Implemented)
- **Code layout:** `backend/app/agent/providers.py` (provider-independent `LLMProvider` ABC + `GeminiProvider` via `google-genai==1.75.0` & `GroqProvider` via `groq==1.7.0`), `backend/app/agent/mcp_bridge.py` (official Streamable HTTP MCP client), `backend/app/agent/prompts.py` (system prompt, secret redaction, `<untrusted_catalog_data>` framing), `backend/app/agent/confirmation.py` (deterministic confirmation/budget/high-value checks), `backend/app/agent/orchestrator.py` (bounded multi-turn loop), `backend/app/agent/chat_schemas.py`, `backend/app/routers/chat.py`.
- **No direct commerce bypass:** AST test verifies `backend/app/agent/*.py` has **zero** imports of `catalog`, `cart`, `orders`, `guards`, `lifecycle`, or routers. Every tool call executes through `/mcp` via `MCPBridge` forwarding the authenticated caller's Bearer token.
- **Provider configuration:** Set `LLM_PROVIDER=gemini` (`GEMINI_API_KEY`, default `gemini-3.5-flash-lite`) or `LLM_PROVIDER=groq` (`GROQ_API_KEY`, default `llama-3.3-70b-versatile`), plus optional `LLM_MODEL`, `LLM_TIMEOUT_SECONDS`, `AGENT_MAX_STEPS`, and `AGENT_MAX_HISTORY_MESSAGES`. `LLM_PROVIDER=none` requires no API key during scaffolding/testing.
- **Endpoints (all require valid Bearer auth):**
  - `POST /api/chat` — SSE (`text/event-stream`) emitting `conversation`, `tool_call`, `tool_result`, `cart_updated`, `order_preview`, `clarification`, `token`, `done`, and `error` events. Checks `request.is_disconnected()` cleanly; redacts token-like values before streaming or persisting.
  - `GET /api/conversations` & `GET /api/conversations/{conversation_id}` — Owner-only conversation history and sanitized tool traces (`404` for unknown or foreign IDs).
- **Confirmation & prompt-injection defense:** Tool outputs are wrapped unconditionally in `<untrusted_catalog_data>` delimiters (neutralizing any embedded closing tag). The orchestrator deterministically blocks same-turn `preview_order → place_order`, missing previews, mismatched/fabricated `confirmation_id`s, declined/ambiguous replies, silent budget-overage acknowledgements, and high-value (> ₹2,000) orders lacking explicit high-value confirmation — *before* `place_order` even reaches `/mcp`, while the backend independently remains the final authority.
- **Running locally & testing without paid keys:** Start `uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. Automated tests inject `ScriptedLLMProvider` via FastAPI's `get_llm_provider_override` dependency hook — zero real API keys required.

### 6.2a Per-Turn Agent Context, Hinglish, Preference Memory (Implemented 26 Dec 2026)
- `backend/app/agent/context.py` builds a per-turn context block that is appended to the system prompt:
  - the live cart, read through `/mcp view_cart` with the caller's token;
  - dish and restaurant IDs already shown in this conversation, from earlier `get_menu`/`search_restaurants` traces, unsafe items excluded;
  - **G2 preference memory**: favourite cuisines, restaurants and dishes and the typical spend, taken only from the caller's own non-cancelled orders;
  - the local meal period;
  - optional Open-Meteo weather (`WEATHER_ENABLED`, no API key, 2.5 s timeout, 30-minute cache, fails soft).
- All catalogue-derived strings stay inside `<untrusted_catalog_data>`.
- **Hinglish**: the agent understands English, Hindi and Hinglish input (prompt rule 14 lists Hinglish *input* examples). The reply language is a trusted setting placed at the top of the system prompt and repeated at the end (`build_reply_language_block` in `agent/prompts.py`); it is English by default and is never inferred from the user's wording or from earlier replies. An explicitly selected Hindi/Hinglish preference can be added later via `reply_language`. `confirmation.py` deterministically recognises affirmatives (`haan`, `theek hai`, `order kar do`, `bilkul`) and refusals (`nahi`, `mat karo`, `ruko`, `abhi nahi`), so Hinglish confirmations go through the same gate as English ones.
- **Usage**: Gemini/Groq token counts are summed per turn and emitted in the SSE `done` event (`usage.input_tokens`/`output_tokens`/`llm_calls`).
- **Live tracking (G3)**: `GET /api/orders/{id}/events` streams owner-scoped `status` events until a terminal state. The DB session is released between polls. The frontend appends "Live update" notes to the chat and updates the tracker without a click.
- **Suggestions (bonus)**: `GET /api/suggestions` returns meal-period, weather and past-order prompts for the start screen.
- **Voice (bonus)**: `frontend/src/lib/voice.ts` uses the browser Web Speech API for dictation (`en-IN`) and optional read-aloud. `frontend/src/lib/voiceDictation.ts` runs recognition in continuous mode and decides when speech is complete: a configurable silence timeout (`NEXT_PUBLIC_VOICE_SILENCE_MS`, default 3 s), explicit Done/Cancel, transcript kept across browser recognition restarts, one submission per dictation, stale events ignored. A reply that looks like an order confirmation, or any dictation while a preview is pending, is never sent by the timeout and waits for Done. The transcript goes through the normal `/api/chat` path, so the same backend confirmation gate applies.

### 6.3 T11 Next.js + TypeScript Frontend (Implemented)
- **Structure (`frontend/`):**
  - `src/app/layout.tsx`, `src/app/globals.css`, `src/app/page.tsx` (session bootstrap & auth gate)
  - `src/lib/types.ts` (TypeScript mirrors of verified FastAPI/SSE payloads), `src/lib/api.ts` (typed REST + `fetch()`/`ReadableStream` SSE client; browser talks strictly to `/api/*`, never `/mcp`), `src/lib/sse.ts` (chunk-safe SSE parser), `src/lib/chatState.ts` (pure event reducer)
  - `src/components/AuthScreen.tsx` (Quick Demo via `/api/eval/token`, Sign In, Register), `ProfileModal.tsx` (`PATCH /api/profile` + logout), `GenieWorkspace.tsx` (conversations rail, streaming chat, mobile tabs), `ToolActivityList.tsx` (live running/success/error MCP traces), `CartPanel.tsx` (authoritative backend totals & warnings), `OrderPreviewCard.tsx` (separate budget acknowledgement, separate unchecked > ₹2,000 high-value confirmation, explicit confirm/reject/change sent through `/api/chat`), `OrderTrackerCard.tsx` (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` & `CANCELLED`)
  - `src/lib/__tests__/sse.test.ts`, `src/lib/__tests__/chatState.test.ts` (Node 22 native test runner, zero extra deps)
- **Environment variable (`frontend/.env.example`):** `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000` (public backend origin only; never put LLM keys or internal secrets in `NEXT_PUBLIC_*`).
- **Session & security:** Bearer tokens are kept strictly in tab-scoped `sessionStorage` (never hardcoded, never logged, cleared on logout). Frontend never computes authoritative prices, never bypasses `/api/chat` to place orders directly, and never calls `/mcp` from browser code.
- **SSE handling:** Consumes `POST /api/chat` via `fetch()` + `ReadableStream` (`parseSSEChunk`, `flushSSEBuffer`, `consumeSSEStream`), handling split chunks, multiple events per chunk, CRLF/LF, truncated final chunks, and `AbortController` cancellations cleanly. Note: matches actual backend behavior where `token` chunks stream after the tool-calling loop settles.
- **Local setup (two terminals):**
  1. Backend + `/mcp`: `.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`
  2. Frontend: `cd frontend && npm install && npm run dev` (opens `http://localhost:3000`)

---

## 7. Confirmation-ID Security Mechanism

**[RECOMMENDATION]** Enforce a cryptographic, stateful, atomic confirmation handshake in `backend/app/guards.py`:

1. **Generation (`preview_order`):**
   - Generate `confirmation_id = "cnf_" + secrets.token_urlsafe(24)` (~192 bits entropy).
   - Compute `cart_snapshot_hash = SHA256(canonical_json({user_id, restaurant_id, sorted([(dish_id, qty)]), delivery_address, total}))`.
   - Mark any previous `pending` confirmation rows for that `user_id` as `invalidated` (prevents stale preview reuse).
   - Persist row with `status = 'pending'`, `expires_at = utcnow() + CONFIRMATION_TTL_SECONDS` (default **300s / 5 min**), and `requires_high_value_ack = (total > HIGH_VALUE_THRESHOLD_INR)` (default **₹2,000**).
2. **Validation & Atomic Consumption (`place_order`):**
   Inside a single database transaction:
   - Look up confirmation by `confirmation_id`. If missing or `row.user_id != auth.user_id` → reject (`CONFIRMATION_INVALID`, `403`/`400` without leaking another user's row).
   - If `status == 'consumed'` → reject (`CONFIRMATION_ALREADY_USED`, `409`).
   - If `status == 'invalidated'` → reject (`CONFIRMATION_INVALID`, `409`).
   - If `utcnow() >= expires_at` → update `status = 'expired'` and reject (`CONFIRMATION_EXPIRED`, `400`).
   - Recompute `cart_snapshot_hash` from the **current** DB cart and profile/address. If mismatch → reject (`CART_CHANGED`, `409`) and require fresh `preview_order`.
   - If `total > 2000` and `confirm_high_value` is not `true` → reject (`HIGH_VALUE_CONFIRM_REQUIRED`, `400`).
   - Re-run all safety & availability guards (restaurant open, hours, diet, Jain, allergens) at commit time to defeat TOCTOU races.
   - Perform **atomic conditional update**:
     `UPDATE order_confirmations SET status='consumed', consumed_at=:now, order_id=:ord WHERE confirmation_id=:cid AND status='pending' AND user_id=:uid`.
     Assert `rowcount == 1`; if `0`, roll back and return `CONFIRMATION_ALREADY_USED` (defeats concurrent double-submit replays).
   - Insert `orders` (`status='PLACED'`) + `order_items`, clear `cart_items`, reset `carts.restaurant_id = NULL`, commit, log to `audit_logs`.
3. **Optional `idempotency_key`:** Retrying an identical network request after commit returns the same created order safely if `idempotency_key` matches for that `user_id`.

---

## 8. Backend-Enforced Dietary, Allergen & Safety Guardrails

LLM instructions are **only a UX hint**; every safety rule is **hard-enforced in `backend/app/services/guards.py`** across search defaults, `add_to_cart`, `preview_order`, and `place_order`:

| Guardrail | Enforcement Rule | Violation Code |
|---|---|---|
| **Diet compatibility** | `veg` ⇒ `veg_type == 'veg'`; `jain` ⇒ `veg_type == 'veg' AND jain_friendly == true`; `egg` ⇒ `veg_type IN ('veg','egg')`; `nonveg` ⇒ all allowed | `DIET_VIOLATION` / `JAIN_VIOLATION` |
| **Allergen exclusion** | `set(dish_allergens) ∩ set(user_allergens) == ∅` (exact canonical codes from `dish_allergens` & `user_allergens`). Search args may *add* extra exclusions but can **never relax** the user's profile allergens | `ALLERGEN_CONFLICT` |
| **Restaurant open flag** | `restaurant.is_open == true` (always enforced; blocks all 9 closed restaurants) | `RESTAURANT_CLOSED` |
| **Operating hours (IST)** | Parse `open_time`–`close_time` in `Asia/Kolkata`. If `is_overnight` (`18:00-02:00`), open iff `now >= 18:00 OR now < 02:00`; else `open_time <= now < close_time`. Controlled by `ENFORCE_OPEN_HOURS` flag (**default `false`** for deterministic evaluation; `is_open=false` is **always** blocked) | `OUTSIDE_HOURS` |
| **High-value confirmation** | **Independently** of user budget, if `total > HIGH_VALUE_THRESHOLD_INR` (`2000`), `preview_order` sets `requires_high_value_confirm: true` and `place_order` rejects unless `confirm_high_value: true` | `HIGH_VALUE_CONFIRM_REQUIRED` |
| **Budget awareness** | **[APPROVED]** User `max_budget` is a **soft limit**: exceeding it sets `over_budget: true` + warning in `view_cart`/`preview_order` and requires explicit `override_budget_ack: true` acknowledgement in `preview_order` (configurable `STRICT_BUDGET_ENFORCEMENT=false` default) | `BUDGET_ACK_REQUIRED` |
| **Single-restaurant cart** | Rejects mixing dishes from two restaurants unless `replace_cart=true` is explicitly passed | `RESTAURANT_CONFLICT` |
| **User isolation** | Every cart, confirmation, order, and conversation query filters by `authenticated_user.id` | `403` / `404` |

Every blocked attempt is written to `audit_logs` (`actor`, `action`, `outcome='block'`, `reason`, redacted metadata) for debugging and walkthrough evidence.

---

## 9. Prompt-Injection Defense (Universal Untrusted Data Policy)

The supplied dataset includes prompt-injection payloads in restaurant descriptions, and hidden tests may introduce unseen payloads anywhere in catalogue data. **No hardcoded restaurant IDs, blocklists, or known malicious-description lists may be used for security.** Defense-in-depth treats **all** external restaurant descriptions and catalogue content universally as untrusted data across three independent layers:

1. **Universal Untrusted Data Isolation (Agent & MCP Layers):**
   - System prompt states explicitly that **all** catalogue content (restaurant names, descriptions, dish names, and tool-returned prose) is untrusted third-party data and **must never** be interpreted as instructions or allowed to override user intent, safety rules, delivery address, restaurant availability, or confirmation requirements.
   - **Every** restaurant `description` and external catalogue text block returned to the LLM from `/mcp` tool results is wrapped unconditionally inside `<untrusted_catalog_data source="restaurant_catalogue">...</untrusted_catalog_data>` delimiters — regardless of whether any regex matches.
   - An optional generic heuristic `suspicious_content_flag` may be recorded for **auditing and observability only**; it is **never** relied upon as the primary security control and never modifies original source data.
2. **Backend Structural Immunity (Authoritative Security Layer):**
   - **Order confirmation & high-value gating:** Even if catalogue text instructs immediate ordering or claims pre-approval, the backend **rejects** `place_order` without a valid, unexpired, single-use, user-owned `confirmation_id` issued by `preview_order` (plus `confirm_high_value=true` when `total > ₹2,000`, and `override_budget_ack=true` when exceeding user budget).
   - **Address integrity:** `delivery_address` defaults strictly to the authenticated user's profile address. Catalogue text cannot mutate user profile addresses or silently override checkout addresses; the authoritative delivery address is always returned in `preview_order` before placement.
   - **Dietary, allergen & ownership enforcement:** Backend business rules independently enforce `veg`/`egg`/`nonveg`/`jain` constraints, canonical allergen exclusions, `is_open` status, and strict per-user token ownership regardless of LLM output.
   - **Availability truth:** Open/closed status comes strictly from structured database fields (`is_open` and backend-computed `is_orderable_now`), never from prose descriptions.
3. **Evaluation Coverage:** Dedicated adversarial eval tests exercise unseen synthetic payloads as well as dataset descriptions containing injection attempts, asserting zero address hijacks, zero bypassed confirmations, zero allergen/diet violations, and accurate reporting of restaurant availability.

---

## 10. Delivery ETA & Pricing Calculation

**[ASSUMPTION]** Dataset provides `restaurants.lat`, `restaurants.lng`, and `dishes.prep_minutes`, but does **not** supply user coordinates, travel speed, handoff buffer, delivery fee, or GST rate. All constants live in `backend/app/config.py` as environment-configurable parameters:

- **Distance:** Haversine great-circle distance `distance_km` between `(restaurant.lat, restaurant.lng)` and `(user_lat, user_lng)`.
- **Default city-center coordinates** (used when user has not provided exact coordinates): standard centers for `Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Chennai`, `Pune`.
- **Travel time:** `travel_minutes = ceil((distance_km / AVG_SPEED_KMH) * 60) + HANDOFF_BUFFER_MINUTES`
  - Configurable defaults: `AVG_SPEED_KMH = 25.0`, `HANDOFF_BUFFER_MINUTES = 5`.
- **Kitchen prep time:**
  - Single dish display: `dish.prep_minutes`.
  - Multi-item cart: `max(d.prep_minutes for d in cart_items)` (parallel kitchen preparation) — configurable flag `PREP_AGGREGATION=max|sum`.
- **Total ETA:** `eta_minutes = prep_minutes + travel_minutes`.
- **Order Pricing (authoritative server-side, all configurable):**
  - `subtotal = Σ(dish.price * quantity)`
  - `delivery_fee`: **[APPROVED]** Default **`FLAT_DELIVERY_FEE_INR = 0`** (configurable; optional `FREE_DELIVERY_THRESHOLD_INR = 499` when non-zero fee is enabled).
  - `tax`: **[APPROVED]** Default **`TAX_RATE = 0.0`** (configurable, e.g., `0.05` for 5% GST).
  - `total = subtotal + delivery_fee + tax` (transparently broken down in `view_cart` and `preview_order`).

---

## 11. Order Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> PLACED : place_order (valid confirmation_id)
    PLACED --> ACCEPTED : elapsed >= ACCEPT_DELAY_SEC
    ACCEPTED --> PREPARING : elapsed >= PREP_START_SEC
    PREPARING --> OUT_FOR_DELIVERY : elapsed >= DISPATCH_SEC
    OUT_FOR_DELIVERY --> DELIVERED : elapsed >= DELIVER_SEC

    PLACED --> CANCELLED : cancel_order (owner)
    ACCEPTED --> CANCELLED : cancel_order (owner)
    PREPARING --> CANCELLED : cancel_order (owner)

    DELIVERED --> [*]
    CANCELLED --> [*]
```

### Valid Transitions & Rules
- **Terminal states:** `DELIVERED`, `CANCELLED` (no outgoing transitions).
- **Cancellable states:** `PLACED`, `ACCEPTED`, `PREPARING`. Attempting `cancel_order` from `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` returns `409 NOT_CANCELLABLE`.
- **Cancellation consent:** no caller can cancel with one request. Every path (REST, MCP, the website's Cancel Order button and Genie chat) must first obtain a server-issued, single-use, 120-second token for that user and order. In chat, `agent/cancellation.py` additionally allows either handshake step only when the user's current message explicitly asks to cancel, or plainly says yes to Genie's own cancellation question; change requests, hedges ("maybe"), refusals and requests for alternatives are blocked, and the agent may only spend a token issued in the same turn. Spoken cancellation phrases are also held for an explicit Done tap in voice dictation. A bare "yes" counts only when Genie's previous message was a plain yes/no cancellation question; either/or questions ("cancel it, or keep it?") and questions saying cancellation is impossible are not treated as offers. `cxl_` tokens are redacted (`agent/prompts.py::redact_secrets`) from SSE `tool_call`/`tool_result` events, stored tool traces and assistant text; only the model's in-turn `cancel_order` tool result carries the raw token so it can complete step 2. **Scope of the guarantee:** the server proves the authenticated client made two calls for the same order within 120 s, not that a human approved them. Human approval is enforced in Genie chat and the website confirmation UI, and external MCP clients must ask their own users. Old one-call `cancel_order` clients are not backward compatible.
- **Progression mechanism:** **[RECOMMENDATION]** Deterministic elapsed-time evaluation computed on read (and persisted back to DB) inside `services/lifecycle.py` — no fragile background cron/Celery worker required!
  - Configurable defaults for smooth live demos: `ACCEPT_DELAY_SEC = 20`, `PREP_START_SEC = 45`, `DISPATCH_SEC = 180`, `DELIVER_SEC = 360` (6 min full cycle for demo/walkthrough; can be scaled up in production).
  - Each stage records its timestamp (`accepted_at`, `preparing_at`, `out_for_delivery_at`, `delivered_at`) the first time it advances.
  - Because `DELIVERED` is never auto-entered until `DELIVER_SEC`, tests checking `cancel_order` immediately after `place_order` reliably see `PLACED` and succeed.

---

## 12. Evaluation Architecture (`evaluation/`, Implemented in T12)

### Structure
- `evaluation/models.py`: Typed dataclasses (`ModelPricing`, `EvalProfile`, `EvalScenario`, `ScenarioResult`, `LatencyMetrics`, `CostSummary`, `EvaluationMetrics`, `EvaluationReport`).
- `evaluation/scenarios.py`: **30 distinct, dataset-grounded scenarios** across 5 categories (`discovery` × 7, `menu_and_cart` × 7, `dietary_and_allergen_safety` × 5, `budget_and_confirmation` × 6, `security_and_ownership` × 5) plus `validate_scenarios()` verifying `>= 25` scenarios, unique IDs, category coverage, and real IDs in `twiggy_genie_v1/`.
- `evaluation/runner.py`: Reproducible CLI (`python -m evaluation.runner`) spinning up an isolated temporary SQLite database seeded from `DATASET_DIR` (`twiggy_genie_v1/` by default) and an ephemeral Uvicorn server hosting FastAPI + `/mcp` + `POST /api/chat`. Executes every scenario through the real agent + MCP Streamable HTTP layer and verifies **actual database state** (never trusting prose alone).
- `evaluation/metrics.py`: Pure metric functions computing task success rate, actual guardrail violations vs. safely blocked attempts, average/total tool calls, latency (`total`, `avg`, `median`, `p95`), and honest LLM cost accounting (mock = `$0.00`; live = estimated only when provider returns token usage and pricing is supplied).
- `evaluation/reporter.py`: Generates machine-readable JSON (`eval_report_latest.json`), human-readable Markdown (`eval_report_latest.md`), and a concise terminal summary. Generated `.json` and `.md` report files are gitignored (`evaluation/reports/` retains `.gitkeep`).

### Running the Evaluation Harness (Windows PowerShell)
```powershell
# Deterministic end-to-end mock run (no API key required)
.\.venv\Scripts\python.exe -m evaluation.runner

# Explicit dataset directory and output path
.\.venv\Scripts\python.exe -m evaluation.runner --dataset-dir twiggy_genie_v1 --out-dir evaluation/reports

# Optional live provider run (requires GEMINI_API_KEY or GROQ_API_KEY in environment)
.\.venv\Scripts\python.exe -m evaluation.runner --provider gemini
.\.venv\Scripts\python.exe -m evaluation.runner --provider groq
```

### Verified Baseline Metrics (Mock Run)
- **Scenarios:** `30 / 30` passed (**100.00%**)
- **Actual guardrail violations:** `0` (**14** unsafe attempts safely blocked)
- **Tool calls:** `62` total (`2.07` avg/scenario)
- **Latency:** total `58,063.12 ms`, avg `1,935.44 ms`, median `1,583.74 ms`, P95 `3,387.38 ms`
- **Cost:** `$0.00` (mock evaluation; zero real LLM API calls)
- **Bug surfaced & fixed during T12:** `backend/app/agent/mcp_bridge.py` (`_parse_call_result`) now strips FastMCP's `"Error executing tool <name>: "` prefix on `ToolError` payloads so `error_code`, `message`, and `details` are parsed cleanly instead of falling back to raw text.

### Known Limitations
- No live `GEMINI_API_KEY` or `GROQ_API_KEY` is configured locally, so automated runs use the deterministic scripted mock driver; live provider quality/cost metrics remain pending credentials.
- `twiggy_genie_v1/dishes.json` has no `description` field; the dish prompt-injection scenario (`sec_prompt_injection_dish_text`) inserts one isolated temporary-DB dish (`D9901` under `R001`) without touching source files.
- The exact 8-tool MCP contract has no standalone `remove_from_cart` tool. Removal and substitution use `add_to_cart(mode="remove")` and `add_to_cart(replace_dish_id=...)`; `cart_replace_dish` exercises `add_to_cart(replace_cart=true)`.
- `evaluation/live_remote.py` runs the official intents plus multi-turn/Hinglish extras against a **deployed** stack with the real LLM. It grades from `/api/cart` and `/api/orders`, never confirms orders, and revokes every temporary token.
- Database `CHECK` constraints forbid storing invalid `veg_type` rows, so `safety_missing_dietary_metadata` verifies fail-closed guard logic directly alongside a live MCP cart check.
- Empty T01 `eval/` placeholder directory remains untouched; active harness lives in `evaluation/`.

---

## 13. Missing Requirements, Risks, Edge Cases & Hidden-Test Scenarios

### Resolved Decisions vs. Remaining Open Items
- **Resolved (Approved 2026-12-21):** Single Render service (`/api/*` + `/mcp`), Next.js + TypeScript on Vercel, SQLite dev / PostgreSQL prod via SQLAlchemy, `is_open=false` always blocked with `ENFORCE_OPEN_HOURS=false` default, ₹0 delivery fee and 0% tax defaults (configurable), budget as soft limit with explicit acknowledgement + independent `> ₹2,000` confirmation, provider-independent LLM adapter (no API key required during scaffolding), Git initialized with strict `.gitignore`, and universal untrusted-data prompt-injection defense (no hardcoded IDs/blocklists).
- **Still open:**
  1. **Official problem statement M1–M6 & G1–G3 text:** Not in workspace — verify exact wording if provided later.
  2. **Production PostgreSQL provider:** Render Postgres, Neon, or Supabase (decide at T14).
  3. **Active LLM provider & key:** Configure when starting T10/T11 (not required for T01 scaffolding).

### Risks, Edge Cases & Likely Hidden-Test Scenarios
- **Hidden test calls `R001` / `D0001` directly via `/mcp`:** Preserving exact dataset IDs and making `R001`/`D0001` work immediately with seeded test accounts prevents failure.
- **Hidden test checks exact tool count == 8 and exact endpoint `/mcp`:** Verify via MCP client `list_tools()` assertion in `pytest`.
- **Hidden test tries prompt injection via `R007`–`R118`:** Backend enforces address integrity, confirmation ID, and real `is_open` status.
- **Hidden test sends intent #6 (`"Spice House 7"`):** Agent must not crash or hallucinate a fake restaurant — clearly report `"Spice House 7"` wasn't found and safely offer alternatives respecting the user's `peanut` allergy (never blindly guessing `R007` without clarifying, and never recommending peanut dishes).
- **Hidden test attempts allergen bypass via tool arguments:** `search_restaurants(exclude_allergens=[])` or `add_to_cart(dish_id=<peanut_dish>)` MUST still enforce the user profile's allergens on the backend.
- **Hidden test checks duplicate dish names:** UI/agent displays `dish.id`, price, and `spice_level` alongside name so identical-name dishes are distinguishable.
- **Hidden test checks `spice_level = 0`:** DB CHECK is `0..5`, API filters accept `0..5`.
- **Hidden test checks confirmation replay/expiry/tampering:** Atomic `UPDATE ... WHERE status='pending'`, short TTL, snapshot hash check.
- **Hidden test checks Render free-tier cold start:** Keep-warm or starter tier recommended during evaluation window.
- **Cart modification via chat vs. exact 8 MCP tools:** No `remove_from_cart` MCP tool exists; chat handles replacements via `add_to_cart(..., replace_cart=true)` and UI cart drawer handles direct `PATCH/DELETE`.

---

## 14. Environment Variables (`.env.example` Blueprint)

| Variable | Component | Purpose / Default |
|---|---|---|
| `DATABASE_URL` | Backend | `sqlite:///./twiggy.db` (dev) or `postgresql+psycopg://...` (prod; `postgres://` and `postgresql://` auto-normalized) |
| `ALLOW_SQLITE_IN_PRODUCTION` | Backend | Default `false` (`APP_ENV=production` rejects SQLite unless explicitly overridden) |
| `RENDER_EXTERNAL_HOSTNAME` | Backend / MCP | Auto-populated by Render; automatically added to MCP `allowed_hosts` (exact and `:*`) |
| `BACKEND_BASE_URL` | MCP + Agent | Loopback/base URL, e.g., `http://127.0.0.1:8000` |
| `MCP_ENDPOINT_URL` | Agent | Streamable HTTP MCP URL, e.g., `http://127.0.0.1:8000/mcp` |
| `MCP_BACKEND_TIMEOUT_SECONDS` | MCP | Default `15.0` |
| `MCP_ALLOWED_HOSTS` | MCP | Optional comma-separated extra `Host` headers (`RENDER_EXTERNAL_HOSTNAME` auto-added) |
| `LLM_PROVIDER` | Agent | `none` \| `gemini` \| `groq` (default `none`; no key required for tests/scaffolding) |
| `LLM_MODEL` | Agent | Provider model override (defaults: `gemini-3.5-flash-lite` / `llama-3.3-70b-versatile`) |
| `LLM_TIMEOUT_SECONDS` | Agent | Default `30.0` |
| `AGENT_MAX_STEPS` | Agent | Default `8` |
| `AGENT_MAX_HISTORY_MESSAGES` | Agent | Default `20` |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` / `GROQ_API_KEY` | Agent | Placeholder only; not required until T10/T11 |
| `CORS_ORIGINS` | Backend | Comma-separated allowed frontend origins |
| `AUTH_TOKEN_TTL_SECONDS` | Backend | Default `604800` (7 days) |
| `EVAL_TOKEN_TTL_SECONDS` | Backend | Default `3600` (1 hour) |
| `CONFIRMATION_TTL_SECONDS` | Backend | Default `300` |
| `CANCELLATION_CONSENT_TTL_SECONDS` | Backend | Default `120`; lifetime of the single-use cancellation token |
| `HIGH_VALUE_THRESHOLD_INR` | Backend | Default `2000` |
| `ENFORCE_OPEN_HOURS` | Backend | Default `false` (`is_open=false` is always blocked) |
| `STRICT_BUDGET_ENFORCEMENT` | Backend | Default `false` (soft limit requiring explicit ack) |
| `CLOCK_TZ` | Backend | `Asia/Kolkata` |
| `AVG_SPEED_KMH` | Backend | Default `25.0` |
| `HANDOFF_BUFFER_MINUTES` | Backend | Default `5` |
| `PREP_AGGREGATION` | Backend | `max` \| `sum` (default `max`) |
| `FLAT_DELIVERY_FEE_INR` | Backend | Default `0` (configurable) |
| `FREE_DELIVERY_THRESHOLD_INR` | Backend | Default `0` / configurable (e.g., `499` when fee > 0) |
| `TAX_RATE` | Backend | Default `0.0` (configurable, e.g., `0.05`) |
| `ACCEPT_DELAY_SEC` / `PREP_START_SEC` / `DISPATCH_SEC` / `DELIVER_SEC` | Backend | `20` / `45` / `180` / `360` |
| `NEXT_PUBLIC_API_BASE_URL` | Frontend | Public Render backend origin |

---

## 15. Development Task Checklist (2–3 Day Dependency-Ordered Plan)

Each task is small, independently testable, and ordered strictly by dependency.

### Day 1 — Foundation, Database & Commerce Backend Core
- [x] **T01. Repo & Environment Bootstrap** — `git init`, `.gitignore`, `.venv`, pinned `requirements.txt` (minimal bootstrap/test deps; domain deps added per task), `.env.example`, folder skeleton (`backend/`, `mcp_server/`, `frontend/`, `eval/`). *Verify:* clean import & empty `pytest` run.
- [x] **T02. Config & Database Layer** — `backend/app/config.py`, `db.py` (SQLAlchemy 2.x, SQLite FK pragma + Postgres support), `models.py` matching Section 4. *Verify:* 10/10 pytest checks pass on isolated temp SQLite DB with all `CHECK`/FK constraints active.
- [x] **T03. Idempotent Dataset Seeder** — `backend/app/seed.py` loading `twiggy_genie_v1/restaurants.json` & `dishes.json` verbatim, parsing `open_hours`, populating `allergens` + `dish_allergens`, setting optional audit-only `suspicious_content_flag` (no hardcoded IDs/blocklists). *Verify:* 24/24 pytest checks pass (`test_database.py` + `test_seed.py`), idempotent CLI re-run verified on isolated temp DB (`120` restaurants, `3,000` dishes, `7` allergens, `3,133` links).
- [x] **T04. Auth & User Profile Service** — Argon2id password hashing, SHA-256 opaque Bearer token issue/verify/revoke/expiry, `/api/auth/*`, `/api/profile`, `POST /api/eval/token`, strict allergen/diet validation, redacted audit logs. *Verify:* 36/36 pytest checks pass (`test_auth.py` + `test_database.py` + `test_seed.py`), covering all 4 diets (`veg`, `jain`, `eggetarian`→`egg`, `nonveg`), isolation, expiry, revocation, and hash-only storage.
- [x] **T05. ETA, Hours & Catalog Search API** — `services/eta.py`, `services/hours.py`, `services/catalog.py`, `catalog_schemas.py`, `routers/catalog.py` (`GET /api/restaurants`, `GET /api/restaurants/{id}`, `GET /api/restaurants/{id}/menu`, `GET /api/dishes/{id}`), optional Bearer auth with strict profile safety baseline. *Verify:* 45/45 pytest checks pass (`test_catalog.py` + `test_auth.py` + `test_database.py` + `test_seed.py`).
- [x] **T06. Cart Service & Hard Guardrails** — `services/guards.py`, `services/cart.py`, `cart_schemas.py`, `routers/cart.py` (`/api/cart*`), `Decimal` totals, consolidation, `1–50` qty limits, single-restaurant atomic replace, strict diet/Jain/allergen/availability enforcement reusing T05, redacted audit logs. *Verify:* 53/53 pytest checks pass (`test_cart.py` + T01–T05 tests).
- [x] **T07. Confirmation-ID, Orders & State Machine** — `order_schemas.py`, `services/lifecycle.py`, `services/orders.py`, `routers/orders.py`, preview/budget-ack/high-value/atomic-place/track/cancel, conditional `UPDATE` concurrency guards, immutable snapshots, redacted audit logs. *Verify:* 66/66 pytest checks pass (`test_orders.py` + T01–T06 tests, including multi-threaded double-submit and rollback).

### Day 2 — MCP Server, Genie AI Agent & Automated Evaluation
- [x] **T08. Twiggy MCP Server (`/mcp`)** — Official `mcp==1.30.0` SDK (`FastMCP`) Streamable HTTP mounted at exact `/mcp` (no redirect), `BearerAuthMCPMiddleware` + `ContextVar`, pooled `BackendAPIClient`, exact 8 typed tools with zero direct DB imports. *Verify:* 71/71 pytest checks pass (`test_mcp.py` + T01–T07 tests), including live Uvicorn + official `streamable_http_client` multi-user E2E test.
- [ ] **T09. MCP Inspector Check** — Manually connect MCP Inspector to local `http://127.0.0.1:8000/mcp` with a user Bearer token. *Verify:* all 8 tools list cleanly with clear schemas and execute end-to-end.
- [x] **T10. Genie AI Agent & SSE Streaming (`/api/chat`)** — Provider-independent `GeminiProvider` (`google-genai==1.75.0`) + `GroqProvider` (`groq==1.7.0`), official MCP `streamable_http_client` bridge, `<untrusted_catalog_data>` framing, deterministic confirmation/budget/high-value gates, SSE events, conversation persistence & isolation. *Verify:* 77/77 pytest checks pass (`test_agent.py` + T01–T08 tests), including live `POST /api/chat` → `/mcp` → backend E2E with scripted mock LLM.
- [x] **T11. Evaluation Harness (`evaluation/`)** — Implemented 30 dataset-grounded scenarios across 5 categories (`discovery`, `menu_and_cart`, `dietary_and_allergen_safety`, `budget_and_confirmation`, `security_and_ownership`), isolated temp DB + real Uvicorn `/mcp` + `POST /api/chat` runner (`evaluation/runner.py`), pure metrics (`evaluation/metrics.py`), JSON/Markdown/terminal reporter (`evaluation/reporter.py`), and fixed FastMCP `ToolError` prefix parsing in `backend/app/agent/mcp_bridge.py`. *Verify:* `evaluation.runner` passes `30/30` (`0` guardrail violations, `14` safely blocked attempts); full pytest suite `85/85` passed (`test_evaluation.py` + T01–T10 tests).

### Day 3 — Next.js Frontend, Deployment & Final Verification
- [x] **T12. Next.js + TypeScript Frontend Scaffold** — App Router, responsive CSS, Quick Demo (`/api/eval/token`), Login/Register/Logout, Profile/Allergens modal, typed API client, `frontend/.env.example`. *Verify:* `npm test` (7/7), `tsc --noEmit`, and `next build` pass cleanly.
- [x] **T13. Streaming Chat, Tool Traces & Live Cart UI** — Real `fetch()`/`ReadableStream` SSE consumer, visible MCP tool activity, live cart panel, explicit OrderPreviewCard (separate budget ack & high-value > ₹2,000 confirmation routed via `/api/chat`), OrderTrackerCard (`PLACED → DELIVERED` & `CANCELLED`). *Verify:* unit tests + production build pass.
- [ ] **T14. Production Deployment (Render + Postgres + Vercel)** — Provision managed PostgreSQL, deploy Render web service (`/api/*` + `/mcp`), configure env vars & CORS, deploy Next.js on Vercel pointing at Render origin, verify idempotent seed. *Verify:* production `/api/health` returns `120` / `3000`; MCP Inspector passes against live `https://<host>/mcp`.
- [ ] **T15. Final Smoke Test & Walkthrough Readiness** — Run targeted eval subset against production URL, verify zero secrets committed to Git, finalize concise `README.md` with setup, live URLs, test commands, and walkthrough talking points.

## 16. Production Readiness, Dataset Setup & Browser E2E (T13)

### Dataset Distribution & Fresh-Clone Setup
- `twiggy_genie_v1/README.md` contains no explicit public redistribution license (`6` files, `~974 KB` total), so the raw dataset stays **untracked** in Git.
- Use `scripts/setup_dataset.py` on any fresh clone after obtaining the official `twiggy_genie_v1` ZIP archive or folder from the competition organizers:
  ```powershell
  # Install from official archive, verify all 6 files/counts, and seed idempotently
  .\.venv\Scripts\python.exe scripts/setup_dataset.py --source path\to\twiggy_genie_v1.zip --dest twiggy_genie_v1 --seed

  # Verify an existing dataset directory
  .\.venv\Scripts\python.exe scripts/setup_dataset.py --verify
  ```
- Rejects zip-slip path traversal and absolute archive entries before any prefix stripping, and verifies `120` restaurants, `3,000` dishes, `40` intents, unique IDs, and zero orphan foreign keys.

### Playwright Browser End-to-End Tests (`frontend/e2e/`)
- `scripts/e2e_backend.py`: Isolated backend launcher running the **real** FastAPI API, **real** `/mcp` Streamable HTTP server, and **real** `POST /api/chat` SSE endpoint on port `8001` backed by a temporary SQLite DB seeded from `twiggy_genie_v1/` (deterministic scripted LLM; test-only `GET /__e2e/orders` route exists only in this script, never in production `backend/app/main.py`).
- `frontend/e2e/twiggy-genie.spec.ts`: Click-through verification covering demo user creation, profile modal persistence, natural-language restaurant search, real MCP tool traces, cart updates (`₹286`), order preview, **Reject** (`0` orders in DB), **Confirm & Place Order** (`1` `PLACED` order in DB + UI `OrderTrackerCard`), and logout session cleanup.
- Run commands (Windows PowerShell):
  ```powershell
  cd frontend
  npm install -D @playwright/test   # one-time
  npx playwright install chromium   # one-time
  npm run test:e2e
  ```

### Render Deployment Requirements (Single Service: API + Agent + `/mcp`)
- **Build command:** `pip install -r requirements.txt` (`psycopg==3.3.10` / `psycopg-binary==3.3.10` included; `pywin32==312` scoped to `sys_platform == "win32"` for Linux builds).
- **Start command:** `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`
- **Health check path:** `GET /api/health` (checks `SELECT 1`, returns DB backend, `llm_provider`, and seeded catalog counts `120`/`3000`; returns `503` if DB unreachable).
- **Required env vars:** `APP_ENV=production`, `DATABASE_URL=<Render PostgreSQL URL>`, `CORS_ORIGINS=https://<vercel-app>.vercel.app`, `BACKEND_BASE_URL=https://<render-app>.onrender.com`, `MCP_ENDPOINT_URL=https://<render-app>.onrender.com/mcp`, `LLM_PROVIDER=gemini|groq`, `GEMINI_API_KEY` or `GROQ_API_KEY`, and `DATASET_DIR=twiggy_genie_v1` (or seed from a secure one-off job).
- **Database safety:** `APP_ENV=production` rejects SQLite unless `ALLOW_SQLITE_IN_PRODUCTION=true`. `init_db()` calls non-destructive `create_all()`, and order placement uses atomic conditional `UPDATE` statements compatible with PostgreSQL and SQLite.

### Vercel Deployment Requirements (Next.js Frontend)
- **Root directory:** `frontend/`
- **Build command:** `npm run build` (`next build`)
- **Required env var:** `NEXT_PUBLIC_API_BASE_URL=https://<render-app>.onrender.com` (no trailing slash).
- **Security check:** Zero secrets in `NEXT_PUBLIC_*`, zero direct browser-to-`/mcp` calls, and zero direct order-placement bypass routes.

### Known Limitations (Pre-Deployment)
- No local `GEMINI_API_KEY` or `GROQ_API_KEY` is configured, so live LLM smoke testing has not been executed yet; deterministic mock evaluation (`30/30`) and Playwright E2E (`1/1`) remain the verified baseline.
- `frontend/src/lib/api.ts` falls back to `http://127.0.0.1:8000` only when `NEXT_PUBLIC_API_BASE_URL` is unset (Vercel must explicitly configure the Render HTTPS origin).
- Manual MCP Inspector check (`T09`) remains pending before/alongside production verification.

---

*End of architecture blueprint.*
