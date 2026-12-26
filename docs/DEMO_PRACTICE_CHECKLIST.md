# Twiggy Genie — Demo Practice Checklist

Use this sheet while rehearsing before the walkthrough.  
Check a box only when you can **do or explain it out loud without reading notes**.

---

## A. Pre-Rehearsal Setup
- [ ] Warm up production backend (`GET https://twiggy-genie-api-p3ty.onrender.com/api/health`) and verify `postgresql`, `120` restaurants, `3000` dishes, `gemini`, `/mcp`.
- [ ] Open `https://twiggy-genie-jade-gamma.vercel.app/` in a clean browser tab (no private tokens visible).
- [ ] Confirm backup local demo starts cleanly if needed (`scripts/e2e_backend.py` + `frontend` `npm run dev`).
- [ ] Keep `evaluation/reports/eval_report_latest.md` and `ARCHITECTURE.md` ready in separate tabs.

## B. Architecture & MCP Fluency
- [ ] Draw or trace the full request path from Next.js → `/api/chat` → `/mcp` → `/api/*` → PostgreSQL in under 2 minutes.
- [ ] Explain why the browser never calls `/mcp` or holds LLM API keys.
- [ ] Name all 8 exact MCP tools from memory and explain what each does.
- [ ] Explain the difference between REST and MCP, and why Twiggy Genie keeps both.
- [ ] Explain how Bearer authentication + `ContextVar` enforce per-user isolation across MCP sessions.

## C. Live Ordering & Safety Walkthrough
- [ ] Create a fresh Quick Demo profile (`Vegetarian`, `Dairy` allergy, budget `₹500`, `Bengaluru`).
- [ ] Search restaurants, retrieve menu (`R001`), add safe dish (`D0005`), and point to visible MCP tool traces + Live Cart.
- [ ] Trigger **Order Preview** and point out restaurant, total, ETA, expiry, and single-use `Confirmation ID`.
- [ ] Click **Reject** and show that **zero** orders were created.
- [ ] Re-preview and click **Confirm & Place Order** — explain why preview and placement require separate turns.
- [ ] Trigger a blocked diet/allergen dish (`D0002` / `D0053`) and explain why the backend guardrail (not the prompt) stopped it.
- [ ] Click **Refresh Status** and explain `Refreshing...`, `Last updated`, unchanged-status note, and the deterministic `/mcp` `track_order` fast-path.
- [ ] Explain how `OUT_FOR_DELIVERY` blocks cancellation and syncs the UI immediately.

## D. Evaluation & Honesty Check
- [ ] State the exact test counts without exaggerating:
  - Backend pytest (`102` passed, incl. hidden-matrix tests)
  - Original dataset `intents.json` (`40/40` **mock**, `0` violations, `12` blocked, `$0.00`)
  - Adversarial/contract harness (`30/30` **mock**, `0` violations, `14` blocked, `$0.00`)
  - Frontend tests (`10/10`), typecheck, build
  - Playwright E2E (`2/2`, including 6 viewports `320px–1280px`)
  - T21 live external MCP Inspector CLI (`8/8` tools, `search_restaurants`, `401` rejections)
- [ ] Clearly explain at least 4 known limitations (OAuth discovery, post-loop SSE chunking, mock vs. live eval, boolean-only Jain metadata, unverified live Refresh click-through on an owned order, in-memory rate limiting on `/api/eval/token`).
- [ ] Practice the 2-minute pitch and 5-minute deep dive with a timer.

---

## E. Quick Self-Test (Answers Are in `docs/INTERVIEW_PREP.md` Section 7)

Try answering all 10 out loud **before** checking the answer key:

1. Name all 8 exact MCP tool names exposed at `/mcp`.
2. How and where are Bearer tokens stored in the database?
3. Why can't `preview_order` and `place_order` execute in the same turn?
4. How does a user's budget limit differ from the `₹2,000` high-value threshold?
5. What happens when a user clicks **Cancel Order** after an order has reached `OUT_FOR_DELIVERY`?
6. What causes `Error in standalone SSE writer` in Render logs — is it a crash in `/api/chat`?
7. Why did Gemini 3.5 Flash-Lite need a fix for `thought_signature` during multi-step tool calling?
8. What are the verified test counts across pytest, evaluation harness (and is it mock or live?), frontend unit tests, and Playwright E2E?
9. Name three honest known limitations you should mention proactively in Q&A.
10. What protects the app when a restaurant description contains prompt-injection text (like `R041`)?
