import { expect, test, type Page } from "@playwright/test";

/** Fleece, for the accounts an admin gives it to: the tour on their next visit, and the create screen it leads to. */

const billing = {
  monetization_enabled: true, plan: "scale", subscription_status: "active", subscription_provider: "stripe",
  usage_count: 4, usage_limit: null, remaining: null, usage_minutes: 320, minute_limit: 1500, remaining_minutes: 1180,
  output_short_side: 1080, legacy_hd: false, billing_interval: "month", can_create_task: true, can_schedule_posts: true,
  upgrade_required: false, reason: null, period_end: "2027-01-10T00:00:00Z", max_youtube_duration_seconds: 10800,
};
const editStyles = (fleece: boolean) => ({
  enabled: true, intensities: [...(fleece ? [] : ["off"]), "subtle", "bold", "max"], settings: [],
  defaults: { sfx: true, music: true, music_mood: "auto", zooms: true, shake: true, transitions: true, speed: true, censor: "bleep_bar", grade: "auto", grain: false, progress_bar: false, loop_ending: false, wait_for_it: true, reactions: false },
  music_moods: ["hype", "chill"], grades: ["none"], templates: [], reactions_available: false, graphics_available: fleece,
});

async function mockApp(page: Page, fleece: boolean) {
  const events: { id: string; event: string }[] = [];
  const created: Record<string, unknown>[] = [];
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/tasks/billing-summary", (route) => route.fulfill({ json: billing }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/caption-templates", (route) => route.fulfill({ json: { templates: [{ id: "default", name: "Default", description: "Word captions" }] } }));
  await page.route("**/api/preferences", (route) => route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, (route) => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/tasks/edit-styles", (route) => route.fulfill({ json: editStyles(fleece) }));
  await page.route("**/api/tasks/create", (route) => {
    created.push(route.request().postDataJSON());
    return route.fulfill({ status: 500, json: { detail: "stopped here" } });
  });
  await page.route("**/api/social/providers", (route) => route.fulfill({ json: { enabled: false, providers: [] } }));
  await page.route("**/api/agent/status", (route) => route.fulfill({ json: { available: false, reason: null, access: "none", trial: null, plan: "scale", model: "demo", daily_limit: 0, has_chats: false, chat_opened: false, chat_move: null } }));
  await page.route("**/api/feature-flags", (route) => route.fulfill({ json: { platform: "web", flags: { dynamic_edits: true, fleece } } }));
  await page.route("**/api/feature-tours", (route) => {
    if (route.request().method() === "POST") events.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, createdAt: "2026-01-01T00:00:00Z", seen: ["workflows", "dynamic-edits", "live-clipping", "composer-settings", "studio-editing"] } });
  });
  return { events, created };
}

const TITLE = "Meet Fleece.";

test("introduces Fleece on any page, then goes to the create screen", async ({ page }) => {
  const { events } = await mockApp(page, true);
  await page.goto("/list");
  const showcase = page.getByRole("dialog", { name: TITLE });
  await expect(showcase).toBeVisible();
  await expect(showcase.getByRole("button", { name: "Watch the film" })).toBeVisible();
  if (process.env.SHOTS) { await page.waitForTimeout(2000); await page.screenshot({ path: `${process.env.SHOTS}/showcase.png` }); }

  await showcase.getByRole("button", { name: "See the difference" }).click();
  // The dialog is now named after the chapter it shows.
  const comparison = page.getByRole("dialog");
  await expect(comparison.getByRole("heading", { name: "Cuts a story, not a section" })).toBeVisible();
  await expect.poll(() => comparison.getByLabel("Fleece", { exact: true }).evaluate((video: HTMLVideoElement) => video.currentTime)).toBeGreaterThan(0);
  for (const chapter of ["Follows what’s happening", "Everything lands on the word"]) {
    await comparison.getByRole("button", { name: chapter }).click();
    await expect(comparison.getByRole("button", { name: chapter })).toHaveAttribute("aria-current", "true");
    await expect(comparison.getByRole("heading", { name: chapter })).toBeVisible();
    if (process.env.SHOTS) { await page.waitForTimeout(3500); await page.screenshot({ path: `${process.env.SHOTS}/${chapter.slice(0, 7)}.png` }); }
  }

  await comparison.getByRole("button", { name: "Make a clip" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("Now give it a video")).toBeVisible();
  if (process.env.SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${process.env.SHOTS}/try.png` }); }
  await page.getByRole("button", { name: "Done" }).click();
  // The engine works in the background: the settings say how lively the edits are, not what makes them.
  await page.locator('[data-tour="composer-settings"]').click();
  await expect(page.getByText("Edits: Bold")).toBeVisible();
  await expect(page.getByRole("switch", { name: "Fleece" })).toHaveCount(0);
  // Every clip is made with it, so there is no "off" to pick.
  await page.locator("#composer-settings-row-edits").click();
  await expect(page.getByRole("radio", { name: /^Bold/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /^Off/ })).toHaveCount(0);
  if (process.env.SHOTS) { await page.waitForTimeout(5000); await page.addStyleTag({ content: "nextjs-portal { display: none }" }); await page.screenshot({ path: `${process.env.SHOTS}/edits.png` }); }
  if (process.env.SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${process.env.SHOTS}/settings.png` }); }
  await expect.poll(() => events.map(({ id, event }) => `${id} ${event}`)).toEqual(["fleece shown", "fleece completed"]);

  await page.goto("/list");
  await page.waitForTimeout(1500);
  await expect(page.getByRole("dialog", { name: TITLE })).toBeHidden();
});

test("leaves everybody else alone", async ({ page }) => {
  await mockApp(page, false);
  await page.goto("/list");
  await page.waitForTimeout(1800);
  await expect(page.getByRole("dialog")).toBeHidden();
});

test("fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApp(page, true);
  await page.goto("/");
  const showcase = page.getByRole("dialog", { name: TITLE });
  await expect(showcase).toBeVisible();
  await page.waitForTimeout(1200);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/phone.png` });
  // The way on is on the screen without scrolling.
  await expect(showcase.getByRole("button", { name: "Watch the film" })).toBeInViewport();
  await expect(showcase.getByRole("button", { name: "See the difference" })).toBeInViewport();
  await showcase.getByRole("button", { name: "See the difference" }).click();
  const makeClip = page.getByRole("dialog").getByRole("button", { name: "Make a clip" });
  await expect(makeClip).toBeInViewport();
  await makeClip.click();
  await expect(page.getByText("Now give it a video")).toBeVisible();
});
