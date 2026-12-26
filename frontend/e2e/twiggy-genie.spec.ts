import { expect, test } from "@playwright/test";

const BACKEND_URL = `http://127.0.0.1:${process.env.E2E_BACKEND_PORT || "8001"}`;

test.describe("Twiggy Genie — End-to-End Browser Ordering Flow", () => {
  test("full journey: guest user -> profile -> search -> cart -> reject preview -> confirm order -> track -> logout", async ({
    page,
    request,
  }) => {
    // 1. Open the application.
    await page.goto("/");
    await expect(
      page.getByRole("button", { name: "Start ordering as guest" }),
    ).toBeVisible();

    // 2. Create a demo user with Hyderabad, veg, dairy allergy, ₹500 budget.
    await page.fill("#auth-name", "E2E Tester");
    await page.selectOption("#auth-city", "Hyderabad");
    await page.selectOption("#auth-diet", "veg");
    await page.fill("#auth-budget", "500");
    await page.getByRole("button", { name: "Dairy" }).click();
    await page.getByRole("button", { name: "Start ordering as guest" }).click();

    // Verify workspace loads with saved profile badges and session token stored.
    await expect(page.getByRole("button", { name: /E2E Tester/i })).toBeVisible();
    const tokenPresentBeforeLogout = await page.evaluate(() =>
      Boolean(window.sessionStorage.getItem("twiggy_genie_session_token")),
    );
    expect(tokenPresentBeforeLogout).toBe(true);
    // Scope DB order checks to THIS user (other specs share the e2e database).
    const sessionToken = await page.evaluate(() =>
      window.sessionStorage.getItem("twiggy_genie_session_token"),
    );
    const me = await request.get(`${BACKEND_URL}/api/auth/me`, {
      headers: { Authorization: `Bearer ${sessionToken}` },
    });
    expect(me.ok()).toBe(true);
    const userId = ((await me.json()) as { id: string }).id;

    // 3. Verify the user profile modal reflects backend-persisted settings.
    await page.getByRole("button", { name: /E2E Tester/i }).click();
    const modal = page.getByRole("dialog", { name: "User profile" });
    await expect(modal).toBeVisible();
    await expect(modal.locator("#prof-name")).toHaveValue("E2E Tester");
    await expect(modal.locator("#prof-city")).toHaveValue("Hyderabad");
    await expect(modal.locator("#prof-diet")).toHaveValue("veg");
    await expect(modal.locator("#prof-budget")).toHaveValue("500");
    await modal.getByRole("button", { name: "Dairy" }).waitFor();
    await expect(modal.getByRole("button", { name: "Dairy" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await modal.getByRole("button", { name: "Close" }).click();
    await expect(modal).toBeHidden();

    // Helper to send a message via the real composer UI.
    const composer = page.getByLabel("Message Genie");
    async function sendChat(text: string) {
      await composer.fill(text);
      await page.getByRole("button", { name: "Send" }).click();
    }

    // 4. Send a natural-language restaurant search request.
    await sendChat("Find vegetarian restaurants in Hyderabad");

    // 5. Verify assistant message appears from real SSE response.
    await expect(
      page.getByText(/vegetarian restaurants in Hyderabad via MCP/i),
    ).toBeVisible();

    // 6. Verify actual MCP tool activity appears.
    await expect(page.getByText(/search_restaurants|Searching restaurants/i).first()).toBeVisible();

    // 7. Add an item to the cart (D0005 Idli Sambar, ₹286, veg, allergen-free).
    await sendChat("Add Idli Sambar (D0005) to my cart");
    await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i)).toBeVisible();

    // 8. Verify live cart panel updates with authoritative backend item and price.
    const cartPanel = page.locator("aside.right-panel");
    await expect(cartPanel.getByText(/Idli Sambar/i).first()).toBeVisible();
    await expect(cartPanel.getByText(/₹286/).first()).toBeVisible();

    // 9. Request an order preview.
    await sendChat("Preview my order");

    // 10. Verify displayed price, restaurant, confirmation ID, and confirmation buttons.
    const previewCard = page.getByRole("region", {
      name: "Order preview and confirmation",
    });
    await expect(previewCard).toBeVisible();
    await expect(previewCard.getByText(/₹286/).first()).toBeVisible();
    await expect(previewCard.getByText(/Confirmation ID:/i)).toBeVisible();
    await expect(previewCard.getByRole("button", { name: "Confirm & Place Order" })).toBeVisible();
    await expect(previewCard.getByRole("button", { name: "Reject" })).toBeVisible();

    // 11. Reject the preview and verify NO order exists in the backend database.
    await previewCard.getByRole("button", { name: "Reject" }).click();
    await expect(page.getByText(/have NOT placed the order/i)).toBeVisible();
    const afterReject = await request.get(`${BACKEND_URL}/__e2e/orders?user_id=${userId}`);
    expect(afterReject.ok()).toBe(true);
    const afterRejectJson = (await afterReject.json()) as { count: number };
    expect(afterRejectJson.count).toBe(0);

    // 12. Re-preview and explicitly confirm the safe test order.
    await sendChat("Preview my order again");
    await expect(previewCard).toBeVisible();
    await expect(previewCard.getByText(/Confirmation ID:/i)).toBeVisible();
    await previewCard.getByRole("button", { name: "Confirm & Place Order" }).click();

    // 13. Verify REAL DB order row was created and UI tracker shows PLACED status.
    await expect(page.getByText(/has been placed.*PLACED/i)).toBeVisible();
    const tracker = page.getByLabel("Order tracking");
    await expect(tracker.getByText("Placed", { exact: true }).first()).toBeVisible();
    await expect(tracker.getByText(/ORD-/)).toBeVisible();

    const afterConfirm = await request.get(`${BACKEND_URL}/__e2e/orders?user_id=${userId}`);
    expect(afterConfirm.ok()).toBe(true);
    const afterConfirmJson = (await afterConfirm.json()) as {
      count: number;
      orders: Array<{ id: string; status: string; total: number }>;
    };
    expect(afterConfirmJson.count).toBe(1);
    expect(afterConfirmJson.orders[0].status).toBe("PLACED");
    expect(afterConfirmJson.orders[0].total).toBe(286);

    // 14. Logout and verify session cleanup returns to the auth screen.
    await page.getByRole("button", { name: /E2E Tester/i }).click();
    await modal.getByRole("button", { name: "Log Out" }).click();
    await expect(
      page.getByRole("button", { name: "Start ordering as guest" }),
    ).toBeVisible();
    const tokenPresentAfterLogout = await page.evaluate(() =>
      Boolean(window.sessionStorage.getItem("twiggy_genie_session_token")),
    );
    expect(tokenPresentAfterLogout).toBe(false);
  });

  test("responsive topbar has no horizontal overflow across mobile, tablet, and desktop viewports", async ({
    page,
  }) => {
    await page.goto("/");
    await page.fill("#auth-name", "sweety");
    await page.selectOption("#auth-city", "Hyderabad");
    await page.selectOption("#auth-diet", "nonveg");
    await page.fill("#auth-budget", "1000");
    await page.getByRole("button", { name: "Dairy" }).click();
    await page.getByRole("button", { name: "Start ordering as guest" }).click();
    await expect(page.locator(".profile-pill")).toBeVisible();

    const widths = [320, 360, 390, 430, 768, 1280];
    for (const width of widths) {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 800 });
      const metrics = await page.evaluate(() => {
        const topbar = document.querySelector("header.topbar");
        const pill = document.querySelector(".profile-pill");
        const brand = document.querySelector(".topbar-brand");
        const tRect = topbar?.getBoundingClientRect();
        const pRect = pill?.getBoundingClientRect();
        const bRect = brand?.getBoundingClientRect();
        return {
          innerWidth: window.innerWidth,
          docScrollWidth: document.documentElement.scrollWidth,
          topbarWidth: tRect?.width ?? 0,
          topbarScrollWidth: topbar?.scrollWidth ?? 0,
          topbarClientWidth: topbar?.clientWidth ?? 0,
          pillRight: pRect?.right ?? 0,
          pillLeft: pRect?.left ?? 0,
          brandRight: bRect?.right ?? 0,
        };
      });

      expect(metrics.docScrollWidth, `doc overflow at ${width}px`).toBeLessThanOrEqual(
        metrics.innerWidth,
      );
      expect(metrics.topbarWidth, `topbar width at ${width}px`).toBeLessThanOrEqual(
        metrics.innerWidth,
      );
      expect(
        metrics.topbarScrollWidth,
        `topbar scrollWidth at ${width}px`,
      ).toBeLessThanOrEqual(metrics.topbarClientWidth + 1);
      expect(metrics.pillRight, `profile pill right at ${width}px`).toBeLessThanOrEqual(
        metrics.innerWidth,
      );
      expect(metrics.pillLeft, `brand/pill collision at ${width}px`).toBeGreaterThanOrEqual(
        metrics.brandRight,
      );
    }

    // Confirm mobile tabs switch cleanly at 390px and profile control remains clickable.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: /Cart \(0\) & Tracking/i }).click();
    await expect(page.getByLabel("Order tracking")).toBeVisible();
    await page.getByRole("button", { name: /^Chat$/i }).click();
    await expect(page.getByLabel("Message Genie")).toBeVisible();
    await page.locator(".profile-pill").click();
    await expect(page.getByRole("dialog", { name: "User profile" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();

    // Confirm desktop shows full diet badge + city/budget metadata unchanged.
    await page.setViewportSize({ width: 1280, height: 800 });
    await expect(page.locator(".profile-meta")).toBeVisible();
    await expect(page.locator(".topbar-badge").first()).toBeVisible();
  });
});
