import { expect, test, type Page } from "@playwright/test";

/**
 * Broad interaction coverage beyond the core ordering journey:
 * account register/sign-in/invalid login, cart stepper/remove/clear, order
 * cancellation confirm/keep, live (G3) status pushes, voice input/output
 * (Web Speech API mocked at the browser boundary), contextual suggestions,
 * and responsive layout of the authenticated workspace at 8 viewports.
 * Every journey runs against the real FastAPI + /mcp + SQLite stack.
 */

const pageErrors: string[] = [];

function watchErrors(page: Page) {
  pageErrors.length = 0;
  page.on("pageerror", (err) => pageErrors.push(err.message));
}

async function startGuest(page: Page, name = "Journey Tester", city = "Hyderabad") {
  await page.goto("/");
  await page.fill("#auth-name", name);
  await page.selectOption("#auth-city", city);
  await page.selectOption("#auth-diet", "veg");
  await page.getByRole("button", { name: "Start ordering as guest" }).click();
  await expect(page.locator(".profile-pill")).toBeVisible();
}

async function sendChat(page: Page, text: string) {
  await page.getByLabel("Message Genie").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

async function addIdli(page: Page) {
  await sendChat(page, "Add Idli Sambar (D0005) to my cart");
  await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i).last()).toBeVisible();
}

test.afterEach(() => {
  expect(pageErrors, "uncaught page errors").toEqual([]);
});

test("register, sign out, sign in again, and invalid login shows a clear error", async ({ page }) => {
  watchErrors(page);
  const email = `journey-${Date.now()}@example.com`;
  await page.goto("/");
  await page.getByRole("tab", { name: "Register" }).click();
  await page.fill("#auth-name", "Reg User");
  await page.fill("#auth-email", email);
  await page.fill("#auth-password", "CorrectHorse9!");
  await page.selectOption("#auth-city", "Pune");
  await page.getByRole("button", { name: "Create Account" }).click();
  await expect(page.getByRole("button", { name: /Reg User/i })).toBeVisible();

  await page.getByRole("button", { name: /Reg User/i }).click();
  await page.getByRole("dialog", { name: "User profile" }).getByRole("button", { name: "Log Out" }).click();
  await expect(page.getByRole("tab", { name: "Sign In" })).toBeVisible();

  await page.getByRole("tab", { name: "Sign In" }).click();
  await page.fill("#auth-email", email);
  await page.fill("#auth-password", "WrongPassword1!");
  await page.getByRole("button", { name: "Sign In" }).last().click();
  await expect(page.locator(".alert-error")).toContainText(/invalid email or password/i);

  await page.fill("#auth-password", "CorrectHorse9!");
  await page.getByRole("button", { name: "Sign In" }).last().click();
  await expect(page.getByRole("button", { name: /Reg User/i })).toBeVisible();
});

test("cart stepper, remove and clear update the authoritative backend cart", async ({ page }) => {
  watchErrors(page);
  await startGuest(page, "Cart Tester");
  await addIdli(page);
  const cart = page.getByLabel("Live cart");
  await expect(cart.getByText(/1 × Idli Sambar/)).toBeVisible();

  await cart.getByRole("button", { name: "Increase Idli Sambar" }).click();
  await expect(cart.getByText(/2 × Idli Sambar/)).toBeVisible();
  await expect(cart.getByText("₹572").first()).toBeVisible();

  await cart.getByRole("button", { name: "Decrease Idli Sambar" }).click();
  await expect(cart.getByText(/1 × Idli Sambar/)).toBeVisible();

  await cart.getByRole("button", { name: "Remove Idli Sambar" }).click();
  await expect(cart.getByText(/Your cart is empty/)).toBeVisible();

  await addIdli(page);
  await cart.getByRole("button", { name: "Clear cart" }).click();
  await cart.getByRole("button", { name: "Keep" }).click();
  await expect(cart.getByText(/1 × Idli Sambar/)).toBeVisible();
  await cart.getByRole("button", { name: "Clear cart" }).click();
  await cart.getByRole("button", { name: "Yes, clear" }).click();
  await expect(cart.getByText(/Your cart is empty/)).toBeVisible();

  // Refresh reflects the real backend state.
  await page.reload();
  await expect(page.getByLabel("Live cart").getByText(/Your cart is empty/)).toBeVisible();
});

test("placed order streams live status into chat; cancel needs a second confirmation", async ({ page }) => {
  watchErrors(page);
  await startGuest(page, "Live Tester");
  await addIdli(page);
  await sendChat(page, "Preview my order");
  const preview = page.getByRole("region", { name: "Order preview and confirmation" });
  await preview.getByRole("button", { name: "Confirm & Place Order" }).click();
  await expect(page.getByText(/has been placed/i).first()).toBeVisible();

  const tracker = page.getByLabel("Order tracking");
  await expect(tracker.getByText("Live updates on")).toBeVisible();
  // ACCEPT_DELAY_SEC=8 in the e2e backend: the push arrives without any click.
  await expect(page.getByText(/is accepted by the restaurant/i)).toBeVisible({ timeout: 20_000 });
  await expect(tracker.locator(".badge").first()).toHaveText(/Accepted|Preparing/);

  await tracker.getByRole("button", { name: "Cancel Order" }).click();
  await tracker.getByRole("button", { name: "Keep order" }).click();
  await expect(tracker.getByRole("button", { name: "Cancel Order" })).toBeVisible();

  await tracker.getByRole("button", { name: "Cancel Order" }).click();
  await tracker.getByRole("button", { name: "Yes, cancel order" }).click();
  await expect(page.getByText(/is now CANCELLED/i)).toBeVisible();
  await expect(tracker.getByText(/Order cancelled/i)).toBeVisible();
});

test("voice input sends a spoken order and replies can be read aloud", async ({ page }) => {
  watchErrors(page);
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__spoken = [] as string[];
    class FakeRecognition {
      lang = "";
      interimResults = false;
      continuous = false;
      maxAlternatives = 1;
      onresult: ((e: unknown) => void) | null = null;
      onerror: ((e: unknown) => void) | null = null;
      onend: (() => void) | null = null;
      start() {
        setTimeout(() => {
          const alt = { transcript: "Find vegetarian restaurants in Hyderabad" };
          const result = Object.assign([alt], { isFinal: true });
          this.onresult?.({ resultIndex: 0, results: [result] });
          this.onend?.();
        }, 150);
      }
      stop() {
        this.onend?.();
      }
      abort() {}
    }
    w.webkitSpeechRecognition = FakeRecognition;
    w.SpeechRecognition = FakeRecognition;
    const synth = window.speechSynthesis;
    if (synth) {
      synth.speak = (u: SpeechSynthesisUtterance) => {
        (w.__spoken as string[]).push(u.text);
      };
    }
  });
  await startGuest(page, "Voice Tester");
  await page.getByLabel("Read replies aloud").check();
  await page.getByRole("button", { name: "Speak your order" }).click();
  await expect(page.getByText(/vegetarian restaurants in Hyderabad via MCP/i)).toBeVisible();
  await expect
    .poll(async () => page.evaluate(() => (window as unknown as { __spoken: string[] }).__spoken.join(" ")))
    .toMatch(/vegetarian restaurants/i);
});

test("contextual suggestions render and are clickable", async ({ page }) => {
  watchErrors(page);
  await startGuest(page, "Suggest Tester");
  await expect(page.locator(".context-line")).toContainText(/time in Hyderabad/i);
  const chips = page.locator(".starter-btn");
  await expect(chips.first()).toBeVisible();
  expect(await chips.count()).toBeGreaterThanOrEqual(2);
  await chips.first().click();
  await expect(page.locator(".msg-row.user").first()).toBeVisible();
});

test("authenticated workspace and auth screen fit 8 viewports without overflow", async ({ page }) => {
  watchErrors(page);
  const viewports: Array<[number, number]> = [
    [320, 640], [375, 812], [390, 844], [768, 1024],
    [1024, 768], [1280, 800], [1440, 900], [1920, 1080],
  ];
  await page.goto("/");
  for (const [width, height] of viewports) {
    await page.setViewportSize({ width, height });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `auth overflow at ${width}x${height}`).toBeLessThanOrEqual(0);
  }
  await startGuest(page, "Viewport Tester");
  await addIdli(page);
  for (const [width, height] of viewports) {
    await page.setViewportSize({ width, height });
    const m = await page.evaluate(() => {
      const composer = document.querySelector(".composer-input")?.getBoundingClientRect();
      return {
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        composerVisible: Boolean(composer && composer.width > 120 && composer.bottom <= window.innerHeight + 1),
      };
    });
    expect(m.overflow, `workspace overflow at ${width}x${height}`).toBeLessThanOrEqual(0);
    expect(m.composerVisible, `composer usable at ${width}x${height}`).toBe(true);
    await page.screenshot({ path: `test-results/viewport-${width}x${height}.png` });
  }
  // Mobile: the cart tab exposes the live cart with working controls.
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: /Cart \(1\) & Tracking/i }).click();
  await expect(page.getByLabel("Live cart").getByRole("button", { name: "Increase Idli Sambar" })).toBeVisible();
  const box = await page.getByLabel("Live cart").getByRole("button", { name: "Increase Idli Sambar" }).boundingBox();
  expect((box?.height ?? 0) >= 32 && (box?.width ?? 0) >= 32).toBe(true);
});

test("budget overage and high-value orders need their own explicit steps", async ({ page }) => {
  watchErrors(page);
  await page.goto("/");
  await page.fill("#auth-name", "Budget Tester");
  await page.selectOption("#auth-city", "Bengaluru");
  await page.fill("#auth-budget", "200");
  await page.getByRole("button", { name: "Start ordering as guest" }).click();
  await addIdli(page); // ₹286 > ₹200 budget
  await sendChat(page, "Preview my order");
  const preview = page.getByRole("region", { name: "Order preview and confirmation" });
  await expect(preview.getByRole("button", { name: /Acknowledge Budget Overage/i })).toBeVisible();
  await expect(preview.getByRole("button", { name: "Confirm & Place Order" })).toHaveCount(0);
  await preview.getByRole("button", { name: /Acknowledge Budget Overage/i }).click();
  await expect(preview.getByRole("button", { name: "Confirm & Place Order" })).toBeVisible();

  // Grow the basket above ₹2,000 with the cart stepper: the stale preview disappears.
  const cart = page.getByLabel("Live cart");
  for (let i = 0; i < 7; i += 1) {
    await cart.getByRole("button", { name: "Increase Idli Sambar" }).click();
    await expect(cart.getByText(new RegExp(`${i + 2} × Idli Sambar`))).toBeVisible();
  }
  await expect(preview).toHaveCount(0);
  await sendChat(page, "I acknowledge exceeding my budget. Please preview my order again.");
  await expect(preview.getByText(/₹2,288/).first()).toBeVisible();
  const confirm = preview.getByRole("button", { name: "Confirm & Place Order" });
  await expect(confirm).toBeDisabled(); // high-value checkbox not ticked yet
  await preview.getByRole("checkbox").check();
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(page.getByText(/has been placed for ₹2288/i)).toBeVisible();
});

test("change-order, stop, dismiss and conversation history controls work", async ({ page }) => {
  watchErrors(page);
  await startGuest(page, "Controls Tester");
  await addIdli(page);
  await sendChat(page, "Preview my order");
  const preview = page.getByRole("region", { name: "Order preview and confirmation" });
  await preview.getByRole("button", { name: "Change Order" }).click();
  await expect(page.getByLabel("Message Genie")).toHaveValue("Please change my cart: ");
  await expect(page.getByLabel("Message Genie")).toBeFocused();

  // Stop: hold the next chat response open, then abort it from the UI.
  await page.route("**/api/chat", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 4000));
    await route.continue().catch(() => undefined);
  });
  await page.getByLabel("Message Genie").fill("Find vegetarian restaurants");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByText("Response stopped.")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByText("Response stopped.")).toHaveCount(0);
  await page.unroute("**/api/chat");

  // Conversation history: start a new chat, then reopen the earlier one.
  await page.getByRole("button", { name: "+ New chat" }).click();
  await expect(page.locator(".msg-row")).toHaveCount(0);
  await page.locator(".conv-item").first().click();
  await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i).first()).toBeVisible();
});
