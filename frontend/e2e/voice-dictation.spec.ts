import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { captureChatMessages, installFakeSpeech, speech } from "./fakeSpeech";

/**
 * Voice dictation journeys with the Web Speech API replaced by a scriptable fake
 * (see fakeSpeech.ts) against the real FastAPI + /mcp + SQLite e2e stack.
 *
 * These verify the app's dictation logic only. They are NOT a real microphone
 * test; real speech still needs the manual Chrome check in docs/VOICE_MANUAL_TEST.md.
 *
 * The default silence timeout is 3 s, so most journeys include real waits.
 */

const BACKEND_URL = `http://127.0.0.1:${process.env.E2E_BACKEND_PORT || "8001"}`;
const SILENCE_MS = 3000;
const pageErrors: string[] = [];

async function startGuest(page: Page, name = "Voice Tester") {
  page.on("pageerror", (err) => pageErrors.push(err.message));
  await page.goto("/");
  await page.fill("#auth-name", name);
  await page.selectOption("#auth-city", "Hyderabad");
  await page.selectOption("#auth-diet", "veg");
  await page.getByRole("button", { name: "Start ordering as guest" }).click();
  await expect(page.locator(".profile-pill")).toBeVisible();
}

async function orderCount(page: Page, request: APIRequestContext): Promise<number> {
  const token = await page.evaluate(() => window.sessionStorage.getItem("twiggy_genie_session_token"));
  const me = await request.get(`${BACKEND_URL}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
  const userId = ((await me.json()) as { id: string }).id;
  const res = await request.get(`${BACKEND_URL}/__e2e/orders?user_id=${userId}`);
  return ((await res.json()) as { count: number }).count;
}

const mic = (page: Page) => page.getByRole("button", { name: "Speak your order" });
const done = (page: Page) => page.getByRole("button", { name: "Done speaking" });
const cancel = (page: Page) => page.getByRole("button", { name: "Cancel voice input" });
const transcript = (page: Page) => page.getByTestId("dictation-transcript");

test.beforeEach(() => {
  pageErrors.length = 0;
});

test.afterEach(() => {
  expect(pageErrors, "uncaught page errors").toEqual([]);
});

test("A: a 2-second pause mid-request does not send a partial transcript", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  await s.interim("Find me");
  await s.final("Find me something spicy");
  await page.waitForTimeout(2000);
  expect(sent).toEqual([]);
  await expect(transcript(page)).toHaveText("Find me something spicy");
  await s.interim("vegetarian");
  await s.final("vegetarian under 300");
  await page.waitForTimeout(SILENCE_MS + 1000);

  expect(sent).toEqual(["Find me something spicy vegetarian under 300"]);
  await expect(page.locator(".dictation-panel")).toHaveCount(0);
});

test("B: a pause just under the timeout keeps the rest of the sentence", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  await s.final("I want vegetarian food");
  await page.waitForTimeout(2700); // ~3 s spoken pause; results arrive slightly after the words
  expect(sent).toEqual([]);
  await s.final("but no paneer");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual(["I want vegetarian food but no paneer"]);
});

test("C: a complete request followed by silence is sent once", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).final("Find vegetarian restaurants in Hyderabad");
  await page.waitForTimeout(SILENCE_MS + 2500);
  expect(sent).toEqual(["Find vegetarian restaurants in Hyderabad"]);
  await expect(page.getByText(/vegetarian restaurants in Hyderabad via MCP/i)).toBeVisible();
});

test("D: several natural pauses produce one ordered transcript", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  await s.final("I'd like a veg thali");
  await page.waitForTimeout(1500);
  await s.final("and a sweet lassi");
  await page.waitForTimeout(2000);
  await s.final("from somewhere open now");
  await page.waitForTimeout(1000);
  await s.final("under 400 rupees");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual(["I'd like a veg thali and a sweet lassi from somewhere open now under 400 rupees"]);
});

test("E: Done sends immediately, once, including words still being recognised", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  await expect(done(page)).toBeDisabled(); // nothing heard yet
  await s.final("Find vegetarian restaurants");
  await s.interim("in Hyderabad");
  await expect(transcript(page)).toHaveText("Find vegetarian restaurants in Hyderabad");
  await done(page).click();
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual(["Find vegetarian restaurants in Hyderabad"]);
});

test("F: Cancel discards the dictation, restores typed text, and sends nothing", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await page.getByLabel("Message Genie").fill("draft I typed");
  await mic(page).click();
  await speech(page).final("Place an order for anything");
  await cancel(page).click();
  await expect(page.locator(".dictation-panel")).toHaveCount(0);
  await expect(page.getByLabel("Message Genie")).toHaveValue("draft I typed");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual([]);
});

test("a typed draft is kept (not sent) when a dictation is sent", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await page.getByLabel("Message Genie").fill("my typed draft");
  await mic(page).click();
  await speech(page).final("Find vegetarian restaurants in Hyderabad");
  await done(page).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent).toEqual(["Find vegetarian restaurants in Hyderabad"]);
  await expect(page.getByLabel("Message Genie")).toHaveValue("my typed draft");
});

test("F': Escape cancels too", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).final("Something spicy");
  await page.keyboard.press("Escape");
  await expect(page.locator(".dictation-panel")).toHaveCount(0);
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual([]);
});

test("G: an unexpected recognition end restarts listening and keeps the transcript", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  await s.final("Find vegetarian restaurants");
  await s.endUnexpectedly();
  await expect.poll(() => s.instanceCount()).toBe(2);
  await expect(transcript(page)).toHaveText("Find vegetarian restaurants");
  await s.final("in Hyderabad");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual(["Find vegetarian restaurants in Hyderabad"]);
});

test("H: many interim results update the live transcript without duplication", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  const s = speech(page);
  for (const partial of ["Find", "Find veg", "Find vegetarian", "Find vegetarian restaurants in", "Find vegetarian restaurants in Hyderabad"]) {
    await s.interim(partial);
  }
  await expect(page.locator(".dictation-interim")).toHaveText("Find vegetarian restaurants in Hyderabad");
  await s.final("Find vegetarian restaurants in Hyderabad");
  await expect(page.locator(".dictation-interim")).toHaveCount(0);
  await expect(transcript(page)).toHaveText("Find vegetarian restaurants in Hyderabad");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual(["Find vegetarian restaurants in Hyderabad"]);
});

test("recognition runs in continuous mode with the en-IN locale", async ({ page }) => {
  await installFakeSpeech(page);
  await startGuest(page);
  await mic(page).click();
  await expect.poll(() => speech(page).log()).toContain("start#0 continuous=true lang=en-IN");
  await cancel(page).click();
});

test("confirmation safety: an affirmative is never auto-sent while a preview is pending; no order is placed", async ({
  page,
  request,
}) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page, "Voice Safety");

  await page.getByLabel("Message Genie").fill("Add Idli Sambar (D0005) to my cart");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i).last()).toBeVisible();
  await page.getByLabel("Message Genie").fill("Preview my order");
  await page.getByRole("button", { name: "Send" }).click();
  const previewCard = page.getByRole("region", { name: "Order preview and confirmation" });
  await expect(previewCard).toBeVisible();
  const before = sent.length;

  await mic(page).click();
  await speech(page).final("Yes place the order");
  await page.waitForTimeout(SILENCE_MS + 3000);
  expect(sent.length).toBe(before); // silence did not send it
  await expect(page.locator(".dictation-status")).toContainText(/nothing is sent automatically/i);
  expect(await orderCount(page, request)).toBe(0);

  await cancel(page).click();
  await page.waitForTimeout(1000);
  expect(sent.length).toBe(before);
  expect(await orderCount(page, request)).toBe(0);
  await expect(previewCard).toBeVisible(); // existing Confirm/Reject flow untouched
});

test("confirmation safety: an affirmative-sounding reply is held for Done even without a preview", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).final("haan kar do");
  await page.waitForTimeout(SILENCE_MS + 2000);
  expect(sent).toEqual([]);
  await expect(page.locator(".dictation-status")).toContainText(/never sent automatically/i);
  await done(page).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent).toEqual(["haan kar do"]);
});

test("microphone permission denied shows guidance and sends nothing", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).error("not-allowed");
  await expect(page.getByText(/Microphone permission was denied/i)).toBeVisible();
  await expect(page.locator(".dictation-panel")).toHaveCount(0);
  await expect(mic(page)).toBeVisible();
  expect(sent).toEqual([]);
});

test("a network error keeps what was heard in the message box, unsent", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).final("Spicy paneer under 300");
  await speech(page).error("network");
  await expect(page.getByText(/needs a network connection/i)).toBeVisible();
  await expect(page.getByLabel("Message Genie")).toHaveValue("Spicy paneer under 300");
  await page.waitForTimeout(SILENCE_MS + 1000);
  expect(sent).toEqual([]);
});

test("no-speech with nothing heard ends quietly without sending", async ({ page }) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page);

  await mic(page).click();
  await speech(page).error("no-speech");
  await expect(page.getByText(/didn't catch that/i)).toBeVisible();
  expect(sent).toEqual([]);
});

test("unsupported browser: the microphone button is hidden", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    delete w.SpeechRecognition;
    delete w.webkitSpeechRecognition;
  });
  await startGuest(page);
  await expect(page.getByLabel("Message Genie")).toBeVisible();
  await expect(mic(page)).toHaveCount(0);
});

async function orderStatuses(page: Page, request: APIRequestContext): Promise<string[]> {
  const token = await page.evaluate(() => window.sessionStorage.getItem("twiggy_genie_session_token"));
  const me = await request.get(`${BACKEND_URL}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
  const userId = ((await me.json()) as { id: string }).id;
  const res = await request.get(`${BACKEND_URL}/__e2e/orders?user_id=${userId}`);
  return ((await res.json()) as { orders: { status: string }[] }).orders.map((o) => o.status);
}

test("cancellation consent: a spoken change request and a typed 'maybe' never cancel; spoken 'yes cancel it' needs Done", async ({
  page,
  request,
}) => {
  await installFakeSpeech(page);
  const sent = captureChatMessages(page);
  await startGuest(page, "Cancel Consent");

  // Place an order through the existing, unchanged flow (preview, then explicit Confirm).
  await page.getByLabel("Message Genie").fill("Add Idli Sambar (D0005) to my cart");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Added Idli Sambar \(D0005\) to your cart/i).last()).toBeVisible();
  await page.getByLabel("Message Genie").fill("Preview my order");
  await page.getByRole("button", { name: "Send" }).click();
  const preview = page.getByRole("region", { name: "Order preview and confirmation" });
  await preview.getByRole("button", { name: "Confirm & Place Order" }).click();
  await expect(page.getByText(/has been placed/i).last()).toBeVisible();
  expect(await orderStatuses(page, request)).toEqual(["PLACED"]);
  // The simulated lifecycle may advance PLACED -> ACCEPTED; only CANCELLED matters here.
  const notCancelled = async () => {
    const statuses = await orderStatuses(page, request);
    expect(statuses).toHaveLength(1);
    expect(statuses[0]).not.toBe("CANCELLED");
  };
  const question = /Would you like me to cancel your current order\?/;
  const chatDone = () =>
    page
      .waitForResponse((r) => r.request().method() === "POST" && r.url().includes("/api/chat"))
      .then((r) => r.finished());

  // Voice: an ordinary change request is sent after silence; the model's eager cancel is blocked.
  const before = sent.length;
  let reply = chatDone();
  await mic(page).click();
  await speech(page).final("actually I want to change my order");
  await expect.poll(() => sent.length, { timeout: SILENCE_MS + 5000 }).toBe(before + 1);
  await reply;
  await expect(page.getByText(question).last()).toBeVisible();
  await notCancelled();

  // Typed: "maybe" is not consent.
  reply = chatDone();
  await page.getByLabel("Message Genie").fill("maybe");
  await page.getByRole("button", { name: "Send" }).click();
  await reply;
  expect(sent.length).toBe(before + 2);
  await notCancelled();

  // Voice: "yes cancel it" is held after silence and is only sent by Done.
  await mic(page).click();
  await speech(page).final("yes cancel it");
  await page.waitForTimeout(SILENCE_MS + 3000);
  expect(sent.length).toBe(before + 2);
  await expect(page.locator(".dictation-status")).toContainText(/never sent automatically/i);
  await notCancelled();
  reply = chatDone();
  await done(page).click();
  await reply;
  expect(sent.length).toBe(before + 3);
  expect(sent[sent.length - 1]).toBe("yes cancel it");
  await expect(page.getByText(/has been cancelled/i).last()).toBeVisible();
  expect(await orderStatuses(page, request)).toEqual(["CANCELLED"]);
});
