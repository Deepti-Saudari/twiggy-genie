import { expect, test, type Page } from "@playwright/test";

/**
 * Regression coverage for the responsive header and the conversations sidebar:
 * - the brand, nav and right-hand group never overlap, for any profile length;
 * - the nav moves into the sidebar / drawer when (and only when) it does not fit;
 * - the menu button collapses the desktop sidebar and drives a real mobile drawer
 *   (close button, backdrop, Escape, focus management);
 * - no horizontal page overflow from 320px to 2560px.
 */

const WIDTHS = [320, 360, 375, 390, 430, 768, 1024, 1121, 1280, 1440, 1920, 2560];
const ALL_ALLERGENS = ["Dairy", "Egg", "Gluten", "Peanut", "Shellfish", "Soy", "Tree Nut"];

async function startGuest(page: Page, name: string, allergens: string[] = []) {
  await page.goto("/");
  await page.fill("#auth-name", name);
  await page.selectOption("#auth-city", "Hyderabad");
  await page.selectOption("#auth-diet", "veg");
  for (const label of allergens) {
    await page.getByRole("button", { name: label, exact: true }).click();
  }
  await page.getByRole("button", { name: "Start ordering as guest" }).click();
  await expect(page.locator(".profile-pill")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

async function headerProblems(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const problems: string[] = [];
    const brand = document.querySelector<HTMLElement>(".topbar-brand")!;
    const nav = document.querySelector<HTMLElement>(".topnav")!;
    const right = document.querySelector<HTMLElement>(".topbar-right")!;
    const topbar = document.querySelector<HTMLElement>(".topbar")!;
    if (brand.scrollWidth > brand.clientWidth + 1) problems.push("brand clipped");
    if (topbar.scrollWidth > topbar.clientWidth + 1) problems.push("topbar overflows");
    if (getComputedStyle(nav).visibility !== "hidden") {
      const links = [...nav.querySelectorAll("a")].map((a) => a.getBoundingClientRect());
      const brandRight = brand.getBoundingClientRect().left + brand.scrollWidth;
      if (brandRight > links[0].left + 1) problems.push("brand overlaps nav");
      if (links[links.length - 1].right > right.getBoundingClientRect().left + 1) problems.push("nav overlaps right");
      if (nav.scrollWidth > nav.clientWidth + 1) problems.push("visible nav is clipped");
    }
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) problems.push(`page overflow ${doc.scrollWidth - doc.clientWidth}`);
    return problems;
  });
}

test("header never overlaps or clips for short and very long profiles at every width", async ({ browser }) => {
  for (const profile of [
    { name: "Eval User", allergens: [] as string[] },
    { name: "Venkata Subramaniam Ramachandran", allergens: ALL_ALLERGENS },
  ]) {
    const page = await browser.newPage();
    await startGuest(page, profile.name, profile.allergens);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await page.waitForTimeout(80);
      expect(await headerProblems(page), `${profile.name} at ${width}px`).toEqual([]);

      // When the header nav is hidden, its links must be reachable from the sidebar / drawer.
      const navHidden = await page.locator(".topbar.nav-collapsed").count();
      expect(await page.locator(".drawer-nav a").count(), `drawer nav at ${width}px`).toBe(navHidden ? 4 : 0);
    }
    await page.close();
  }
});

test("long allergen list and name are truncated with the full text kept in a tooltip", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await startGuest(page, "Venkata Subramaniam Ramachandran", ALL_ALLERGENS);
  const allergens = page.locator(".topbar-allergens");
  await expect(allergens).toHaveAttribute("title", /dairy, egg, gluten, peanut, shellfish, soy, tree_nut/);
  await expect(page.locator(".profile-pill")).toHaveAttribute("title", /Venkata Subramaniam Ramachandran/);
});

test("desktop: the menu button collapses and restores the sidebar column (mouse and keyboard)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await startGuest(page, "Sidebar Tester");
  const toggle = page.getByRole("button", { name: "Toggle conversations" });
  const sidebar = page.locator("#conversation-sidebar");

  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(sidebar.getByRole("button", { name: "+ New chat" })).toBeVisible();

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(sidebar.getByRole("button", { name: "+ New chat" })).toBeHidden();
  await expect.poll(async () => (await sidebar.boundingBox())?.width ?? 0).toBeLessThan(4);

  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(sidebar.getByRole("button", { name: "+ New chat" })).toBeVisible();
  await expect.poll(async () => (await sidebar.boundingBox())?.width ?? 0).toBeGreaterThan(200);
});

for (const width of [390, 1024]) {
  test(`drawer at ${width}px: opens, focuses, and closes by button, backdrop and Escape`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await startGuest(page, "Drawer Tester");
    const toggle = page.getByRole("button", { name: "Toggle conversations" });
    const close = page.getByRole("button", { name: "Close conversations" });
    const newChat = page.locator("#conversation-sidebar").getByRole("button", { name: "+ New chat" });

    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(newChat).toBeHidden();

    // Open -> focus moves into the drawer; close button closes and returns focus.
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(newChat).toBeVisible();
    await expect(page.locator(".sidebar-backdrop")).toBeVisible();
    await expect(close).toBeFocused();
    await close.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(newChat).toBeHidden();
    await expect(toggle).toBeFocused();

    // Backdrop click closes.
    await toggle.click();
    await expect(newChat).toBeVisible();
    await page.locator(".sidebar-backdrop").click({ position: { x: width - 20, y: 400 } });
    await expect(newChat).toBeHidden();
    await expect(page.locator(".sidebar-backdrop")).toHaveCount(0);

    // Escape closes (keyboard-only open via Enter).
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(newChat).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(newChat).toBeHidden();
    await expect(toggle).toBeFocused();
  });
}

test("drawer navigation works when the header nav is collapsed", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 844 });
  await startGuest(page, "Nav Tester");
  await expect(page.locator(".topbar.nav-collapsed")).toHaveCount(1);
  await page.getByRole("button", { name: "Toggle conversations" }).click();
  const drawerNav = page.locator(".drawer-nav");
  await expect(drawerNav.getByRole("link", { name: "Profile" })).toBeVisible();
  await drawerNav.getByRole("link", { name: "Profile" }).click();
  // Opening the profile closes the drawer and shows the dialog; Escape closes the dialog.
  await expect(page.getByRole("dialog", { name: "User profile" })).toBeVisible();
  await expect(page.locator(".sidebar-backdrop")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "User profile" })).toHaveCount(0);
});

test("resizing across the drawer breakpoint never leaves the sidebar on screen", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await startGuest(page, "Resize Tester");
  for (const width of [1100, 1080, 1060, 900, 700, 1200, 1500, 1000, 400]) {
    await page.setViewportSize({ width, height: 900 });
    const leaked = await page.evaluate(() => {
      const s = document.querySelector<HTMLElement>("#conversation-sidebar")!;
      const drawer = window.matchMedia("(max-width: 1080px)").matches;
      return drawer && getComputedStyle(s).visibility !== "hidden" && s.getBoundingClientRect().right > 0;
    });
    expect(leaked, `sidebar visible after resizing to ${width}px`).toBe(false);
  }
});
