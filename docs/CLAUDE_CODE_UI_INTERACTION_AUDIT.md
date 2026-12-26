# Twiggy Genie — UI Interaction Audit (Claude Code, 26 Dec 2026)

Every meaningful control in the customer-facing app was inventoried from source (`frontend/src/components/*`, `frontend/src/app/page.tsx`) and exercised in **Playwright Chromium** against the real FastAPI + `/mcp` + seeded SQLite stack (`scripts/e2e_backend.py`, deterministic scripted LLM).
Specs: `frontend/e2e/twiggy-genie.spec.ts` (2 journeys) and `frontend/e2e/product-journeys.spec.ts` (8 journeys). Result: **10/10 passed** (`npx playwright test`; see CLAUDE_CODE_TEST_RESULTS.md). Every product journey also fails on any uncaught page error.

Only Chromium was run. Firefox and WebKit were **not verified**.

## Interaction inventory

| UI element | Expected action | Test performed | Result | Defect found | Fix |
|---|---|---|---|---|---|
| Auth tab "Guest" | Shows guest form | Main journey, viewport journey | PASS | Label read "Quick Demo" | Renamed "Guest"; customer copy throughout |
| Auth tab "Sign In" | Shows email/password form | `register, sign out, sign in again…` | PASS | — | — |
| Auth tab "Register" | Shows full registration form | same | PASS | — | — |
| Name / Email / Password / City / Diet / Budget / Address inputs | Bound, validated (`required`, `minLength`, `min`) | Register + guest journeys | PASS | — | — |
| Allergen chips (`aria-pressed`) | Toggle allergen | Main journey (Dairy), profile modal check | PASS | — | — |
| "Start ordering as guest" | `POST /api/eval/token` → workspace | Main journey | PASS | Button said "Start Ordering with Demo Profile" | Reworded |
| "Create Account" | Register → workspace | Register journey | PASS | — | — |
| "Sign In" (valid) | Login → workspace | Register journey | PASS | — | — |
| "Sign In" (wrong password) | Clear error, no login | Register journey asserts "Invalid email or password" | PASS | — | — |
| ☰ "Toggle conversations" | Opens conversation drawer (mobile) | Covered by layout journeys (visible, no overflow) | PASS (visual) | — | — |
| "+ New chat" | Clears chat, keeps cart | Controls journey (message list empties) | PASS | — | Label shortened |
| Conversation list item | Loads history, preview, tracked order | `change-order, stop, dismiss and conversation history…` (new chat → reopen earlier chat → history restored) | PASS | — | — |
| Profile pill | Opens profile dialog | Main journey | PASS | — | — |
| Profile dialog fields + Save | `PATCH /api/profile` | Main journey verifies persisted values | PASS (read-back) | — | — |
| Profile "Close" | Closes dialog | Main journey | PASS | — | — |
| Profile "Log Out" | Revokes token, returns to auth | Main + register journeys (sessionStorage cleared) | PASS | — | — |
| Starter / suggestion chips | Send that prompt | `contextual suggestions render and are clickable` | PASS | Chips were static | Now from `GET /api/suggestions` (meal period, weather, past orders), with fallback |
| Composer textarea | Enter sends, Shift+Enter newline | All chat journeys | PASS | — | — |
| "Send" | Streams `/api/chat` SSE | All chat journeys | PASS | — | — |
| "Stop" (while streaming) | Aborts the stream | Controls journey (held `/api/chat` response → Stop → "Response stopped.") | PASS | — | — |
| 🎤 "Speak your order" | Dictation → sends transcript | `voice input sends a spoken order…` (Web Speech API mocked at the browser boundary) | PASS | — | New feature |
| "Read replies aloud" | Speaks final reply | Same journey asserts `speechSynthesis.speak` got the reply | PASS | — | New feature |
| Error banner "Dismiss" | Hides error | Controls journey | PASS | — | — |
| Tool activity list | Shows each MCP call | Main journey (`search_restaurants` visible) | PASS | Panel title "Latest Tool Activity" | Renamed "What Genie did" |
| Cart "+" (Increase) | `PATCH /api/cart/items/{id}` qty+1 | Cart journey (₹286 → ₹572) | PASS | **No quantity controls existed** | Added stepper |
| Cart "−" (Decrease) | qty−1 | Cart journey | PASS | Same | Added |
| Cart "×" (Remove at qty 1) | `DELETE /api/cart/items/{id}` | Cart journey → empty state | PASS | Same | Added |
| "Clear cart" → "Keep" / "Yes, clear" | Two-step `DELETE /api/cart` | Cart journey (both branches) | PASS | Missing | Added |
| Cart "Refresh" | Re-reads backend cart | Cart journey (+ page reload persistence) | PASS | Went through the LLM ("Please show my current cart") | Direct `GET /api/cart` |
| "Review & Checkout" | Asks Genie to preview | Code path same as main journey preview | PASS (via chat preview) | Was "Preview Order" | Renamed |
| Preview "Confirm & Place Order" | Places order with the preview's ID only | Main journey (DB row asserted for this user) | PASS | — | — |
| Preview "Reject" | No order created | Main journey (0 orders for this user) | PASS | — | — |
| Preview "Change Order" | Prefills and focuses composer | Controls journey | PASS | — | — |
| Preview "Acknowledge Budget Overage & Re-preview" | Re-preview with explicit acknowledgement; no Confirm button before it | `budget overage and high-value orders…` (₹286 vs ₹200 budget) | PASS | — | — |
| Preview high-value checkbox (> ₹2,000) | Confirm stays disabled until ticked | Same journey (₹2,288 basket built with the stepper; stale preview removed on cart edit; order placed only after tick + confirm) | PASS | — | — |
| Tracker "Refresh Status" | `track_order` via `/mcp` | Main journey | PASS | — | — |
| Tracker live updates | SSE `/api/orders/{id}/events` pushes status into tracker and chat | Live journey: "Live updates on", chat note "is accepted by the restaurant" with no click | PASS | On-demand only (G3 partial) | New SSE push |
| Tracker "Cancel Order" → "Keep order" / "Yes, cancel order" | Second confirmation, then cancel via Genie/MCP | Live journey (both branches; ends "Order cancelled") | PASS | One-click cancel | Added confirmation |
| Mobile tabs "Chat" / "Cart (n) & Tracking" | Switch panes | Responsive journey + viewport journey (cart controls usable at 375px) | PASS | — | — |

## Responsive layout

`authenticated workspace and auth screen fit 8 viewports without overflow`: for 320×640, 375×812, 390×844, 768×1024, 1024×768, 1280×800, 1440×900 and 1920×1080, it asserts zero horizontal overflow on the auth screen and the workspace, and a visible, usable composer. It saves screenshots to `frontend/test-results/viewport-*.png` (git-ignored). At 375px the cart stepper buttons are ≥ 32×32 px.

## Accessibility changes

- Visible `:focus-visible` outlines on buttons, chips, starter prompts, conversation items, auth tabs, profile pill and composer.
- Quantity stepper is a labelled `role="group"`; buttons have item-specific `aria-label`s; the quantity is `aria-live="polite"`.
- Cancellation confirmation uses `role="alertdialog"`; the live tracking indicator is `role="status"`.
- Mic button exposes `aria-pressed` and a state-specific label; the pulse animation respects `prefers-reduced-motion`.

## Not verified

- Firefox / WebKit runs.
- Real microphone capture: Playwright can't grant a real speech stream, so the Web Speech API was mocked at the browser boundary. Real dictation needs a manual check in Chrome or Edge.
