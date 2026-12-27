import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Cart <-> order-preview lifecycle (regression for the production report: add items ->
 * preview -> clear cart -> search -> the old preview and cart were still treated as current).
 *
 * The backend is the source of truth: these tests check both what the page shows and what
 * the backend accepts (stale confirmation IDs are rejected, and no order is created).
 */

const BACKEND_URL = `http://127.0.0.1:${process.env.E2E_BACKEND_PORT || "8001"}`;
const pageErrors: string[] = [];

async function startGuest(page: Page, budget?: string) {
  page.on("pageerror", (err) => pageErrors.push(err.message));
  await page.goto("/");
  await page.fill("#auth-name", "Lifecycle Tester");
  await page.selectOption("#auth-city", "Hyderabad");
  await page.selectOption("#auth-diet", "veg");
  if (budget) await page.fill("#auth-budget", budget);
  await page.getByRole("button", { name: "Start ordering as guest" }).click();
  await expect(page.locator(".profile-pill")).toBeVisible();
}

async function idle(page: Page) {
  await expect(page.locator(".stream-caret")).toHaveCount(0, { timeout: 30_000 });
  await expect(page.locator(".agent-status")).toHaveCount(0, { timeout: 30_000 });
  await expect(page.locator(".badge", { hasText: "Working..." })).toHaveCount(0, { timeout: 30_000 });
}

async function chat(page: Page, text: string) {
  await page.getByLabel("Message Genie").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await idle(page);
}

async function addIdli(page: Page) {
  await chat(page, "Add Idli Sambar (D0005) to my cart");
  await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i).last()).toBeVisible();
}

const previewCards = (page: Page) => page.locator(".preview-wrap");
const liveCart = (page: Page) => page.locator('[aria-label="Live cart"]');

async function previewAndGetCid(page: Page): Promise<string> {
  await chat(page, "Preview my order");
  await expect(previewCards(page)).toHaveCount(1);
  const cid = (await previewCards(page).locator("code").first().textContent())?.trim() ?? "";
  expect(cid).toMatch(/^cnf_/);
  return cid;
}

async function clearCartFromPanel(page: Page) {
  await liveCart(page).getByRole("button", { name: "Clear cart" }).click();
  await liveCart(page).getByRole("button", { name: "Yes, clear" }).click();
  await expect(liveCart(page)).toContainText("0 items");
}

async function token(page: Page): Promise<string> {
  return (await page.evaluate(() => window.sessionStorage.getItem("twiggy_genie_session_token"))) ?? "";
}

async function backendCart(page: Page, request: APIRequestContext) {
  const res = await request.get(`${BACKEND_URL}/api/cart`, { headers: { Authorization: `Bearer ${await token(page)}` } });
  return (await res.json()) as { items: unknown[]; item_count: number; subtotal: number };
}

async function tryPlace(page: Page, request: APIRequestContext, cid: string) {
  const res = await request.post(`${BACKEND_URL}/api/orders`, {
    headers: { Authorization: `Bearer ${await token(page)}` },
    data: { confirmation_id: cid },
  });
  const body = (await res.json()) as { detail?: { error_code?: string } };
  return { status: res.status(), code: body.detail?.error_code ?? null };
}

async function orderCount(page: Page, request: APIRequestContext): Promise<number> {
  const me = await request.get(`${BACKEND_URL}/api/auth/me`, { headers: { Authorization: `Bearer ${await token(page)}` } });
  const userId = ((await me.json()) as { id: string }).id;
  const res = await request.get(`${BACKEND_URL}/__e2e/orders?user_id=${userId}`);
  return ((await res.json()) as { count: number }).count;
}

test.beforeEach(() => {
  pageErrors.length = 0;
});

test.afterEach(() => {
  expect(pageErrors, "uncaught page errors").toEqual([]);
});

test("1. add -> preview -> clear cart: preview, cart and budget warning all reset", async ({ page, request }) => {
  await startGuest(page, "200"); // ₹286 dish > ₹200 budget -> over-budget preview + warning
  await addIdli(page);
  await chat(page, "Preview my order");
  await expect(previewCards(page)).toHaveCount(1);
  const checksTile = page.locator(".status-tile", { hasText: "Checks" });
  await expect(checksTile).toContainText("Over budget");

  await clearCartFromPanel(page);
  await expect(previewCards(page)).toHaveCount(0);
  await expect(liveCart(page)).toContainText("Your cart is empty");
  await expect(checksTile).not.toContainText("Over budget");
  const cart = await backendCart(page, request);
  expect(cart.items).toEqual([]);
  expect(cart.subtotal).toBe(0);
});

test("2. clear cart -> search restaurants: nothing stale comes back", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  await previewAndGetCid(page);
  await clearCartFromPanel(page);

  await chat(page, "Find vegetarian restaurants in Hyderabad");
  await expect(page.getByText(/vegetarian restaurants in Hyderabad via MCP/i).last()).toBeVisible();
  await expect(previewCards(page)).toHaveCount(0);
  await expect(liveCart(page)).toContainText("0 items");
  expect((await backendCart(page, request)).item_count).toBe(0);

  // Reopening the same conversation must not resurrect the old preview from history.
  await page.locator(".conv-item").first().click();
  await expect(page.getByText(/vegetarian restaurants in Hyderabad via MCP/i).last()).toBeVisible();
  await expect(previewCards(page)).toHaveCount(0);
  await expect(liveCart(page)).toContainText("0 items");
});

test("3. preview -> unrelated chat instruction: the old preview stops being shown as current", async ({ page }) => {
  await startGuest(page);
  await addIdli(page);
  await previewAndGetCid(page);

  await chat(page, "Find vegetarian restaurants in Hyderabad");
  await expect(previewCards(page)).toHaveCount(0);
  // The cart itself is untouched by a search.
  await expect(liveCart(page)).toContainText("1 item");
});

test("4. preview -> modify quantity: old preview invalidated in the UI and on the server", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  const cid = await previewAndGetCid(page);

  await liveCart(page).getByRole("button", { name: "Increase Idli Sambar" }).click();
  await expect(liveCart(page)).toContainText("2 items");
  await expect(previewCards(page)).toHaveCount(0);

  expect(await tryPlace(page, request, cid)).toEqual({ status: 409, code: "CART_CHANGED" });
  expect(await orderCount(page, request)).toBe(0);
});

test("5. preview -> clear cart: the old confirmation ID is rejected, even after re-adding the same dish", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  const cid = await previewAndGetCid(page);
  await clearCartFromPanel(page);

  expect(await tryPlace(page, request, cid)).toEqual({ status: 409, code: "CART_CHANGED" });

  // Same cart again (same dish, same quantity): the old ID must still be dead.
  await addIdli(page);
  expect(await tryPlace(page, request, cid)).toEqual({ status: 409, code: "CART_CHANGED" });
  expect(await orderCount(page, request)).toBe(0);
});

test("6. clear cart -> refresh browser: the cart stays empty", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  await previewAndGetCid(page);
  await clearCartFromPanel(page);

  await page.reload();
  await expect(page.locator(".profile-pill")).toBeVisible();
  await expect(liveCart(page)).toContainText("0 items");
  await expect(previewCards(page)).toHaveCount(0);
  expect((await backendCart(page, request)).item_count).toBe(0);
});

test("7. new order after clearing: only the new preview appears, and it places", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  const oldCid = await previewAndGetCid(page);
  await clearCartFromPanel(page);

  await addIdli(page);
  const newCid = await previewAndGetCid(page);
  expect(newCid).not.toBe(oldCid);
  await expect(previewCards(page)).toHaveCount(1);
  await expect(previewCards(page)).toContainText(newCid);
  await expect(previewCards(page)).not.toContainText(oldCid);

  await page.getByRole("button", { name: "Confirm & Place Order" }).click();
  await idle(page);
  await expect(page.locator(".track-step")).toHaveCount(5);
  expect(await orderCount(page, request)).toBe(1);
});

test("8. two consecutive previews: only the latest preview is actionable", async ({ page, request }) => {
  await startGuest(page);
  await addIdli(page);
  const first = await previewAndGetCid(page);
  const second = await previewAndGetCid(page);
  expect(second).not.toBe(first);

  await expect(previewCards(page)).toHaveCount(1);
  await expect(previewCards(page)).toContainText(second);
  await expect(page.getByRole("button", { name: "Confirm & Place Order" })).toHaveCount(1);

  expect(await tryPlace(page, request, first)).toEqual({ status: 409, code: "CONFIRMATION_INVALID" });
  expect(await orderCount(page, request)).toBe(0);
});
