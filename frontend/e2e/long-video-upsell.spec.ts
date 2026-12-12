import { expect, test, type Page } from "@playwright/test";

const pro = {
  monetization_enabled: true, plan: "pro", subscription_status: "active", subscription_provider: "stripe",
  usage_count: 4, usage_limit: null, remaining: null, usage_minutes: 120, minute_limit: 600, remaining_minutes: 480,
  output_short_side: 720, legacy_hd: false, billing_interval: "month", can_create_task: true, upgrade_required: false,
  reason: null, period_end: "2026-12-01T00:00:00Z", max_youtube_duration_seconds: 7200, max_upload_duration_seconds: 7200,
  plan_max_duration_seconds: { pro: 7200, scale: 10800 },
};
const creator = { ...pro, plan: "scale", output_short_side: 1080, minute_limit: 1500, remaining_minutes: 1380, max_youtube_duration_seconds: 10800, max_upload_duration_seconds: 10800 };
const LINK = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
const shots = process.env.PR_SCREENSHOTS_DIR;

async function mockApp(page: Page, billing: () => Record<string, unknown> = () => pro) {
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/tasks/billing-summary", (route) => route.fulfill({ json: billing() }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/caption-templates", (route) => route.fulfill({ json: { templates: [{ id: "default", name: "Default", description: "Word captions" }] } }));
  await page.route("**/api/preferences", (route) => route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, (route) => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/onboarding/status**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/agent/status", (route) => route.fulfill({ status: 401, json: {} }));
}

async function snap(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: false });
}

test("a long stream pasted on Pro: a part to clip, or Creator for all of it with the price", async ({ page }) => {
  await mockApp(page);
  const checks: string[] = [];
  await page.route("**/api/tasks/source-check", (route) => {
    checks.push(route.request().postDataJSON().url);
    return route.fulfill({ json: {
      source_type: "youtube", title: "Demo stream", duration_seconds: 10_020, max_duration_seconds: 7200, fits: false, min_range_seconds: 60,
    } });
  });
  await page.route("**/api/billing/upgrade-preview", (route) => route.fulfill({ json: {
    preview: { plan: "scale", interval: "month", prorated_amount: 1403, currency: "usd" },
  } }));
  let checkout: Record<string, unknown> | null = null;
  await page.route("**/api/billing/checkout", (route) => {
    checkout = route.request().postDataJSON();
    return route.fulfill({ json: { url: "/?resume=generation&billing=upgraded" } });
  });

  await page.goto("/");
  await page.getByRole("textbox").first().fill(LINK);

  // No Generate: the length is checked as soon as the link is in.
  const panel = page.getByTestId("source-range-panel");
  await expect(panel.getByText(/over your 120-minute limit/)).toBeVisible();
  await expect(panel.getByTestId("too-long-upgrade")).toHaveText(/Upgrade to Creator and clip all/);
  await expect(panel.getByTestId("too-long-prorated")).toContainText("$14.03");
  expect(checks).toEqual([LINK]);
  await panel.scrollIntoViewIfNeeded();
  await snap(page, "1-paste-long-stream");

  // Upgrading comes back here with the same link, ready once the new plan is in effect.
  let upgraded = false;
  await page.unroute("**/api/tasks/billing-summary");
  await page.route("**/api/tasks/billing-summary", (route) => route.fulfill({ json: upgraded ? creator : pro }));
  await page.unroute("**/api/tasks/source-check");
  await page.route("**/api/tasks/source-check", (route) => route.fulfill({ json: {
    source_type: "youtube", title: "Demo stream", duration_seconds: 10_020,
    max_duration_seconds: upgraded ? 10_800 : 7200, fits: upgraded, min_range_seconds: 60,
  } }));
  await panel.getByTestId("too-long-upgrade").click();
  // The checkout redirect itself; `/` already matched before it, and the page drops the query once it hydrates.
  await page.waitForURL(/resume=generation/, { waitUntil: "commit" });
  expect(checkout).toMatchObject({ plan: "scale", interval: "month", return_to: "/?resume=generation" });

  const banner = page.getByTestId("resume-banner");
  await expect(banner).toHaveAttribute("data-state", "waiting");
  await expect(page.getByRole("textbox").first()).toHaveValue(LINK);
  upgraded = true;
  await expect(banner).toHaveAttribute("data-state", "ready");
  await expect(banner).toContainText("You're on Creator");
  await expect(page.getByTestId("source-range-panel")).toHaveCount(0);
  await snap(page, "2-back-from-checkout");
});

test("a stream that is still live says so as soon as it is pasted", async ({ page }) => {
  await mockApp(page);
  await page.route("**/api/tasks/source-check", (route) => route.fulfill({ status: 422, json: { detail: {
    code: "SOURCE_IS_LIVE", message: "This YouTube stream is still live.", platform: "YouTube", live_status: "is_live",
  } } }));
  await page.goto("/");
  await page.getByRole("textbox").first().fill(LINK);
  const alert = page.getByTestId("length-error");
  await expect(alert).toContainText("This stream is still live");
  await expect(page.getByTestId("source-range-panel")).toHaveCount(0);
  await snap(page, "3-live-stream");
});

test("a Twitch channel link points at the channel's past broadcasts", async ({ page }) => {
  await mockApp(page);
  await page.goto("/");
  await page.getByRole("textbox").first().fill("https://www.twitch.tv/demochannel");
  const alert = page.getByTestId("length-error");
  await expect(alert).toContainText("That's a Twitch channel, not a recording");
  await expect(alert.getByRole("link", { name: "Open past broadcasts on Twitch" })).toHaveAttribute("href", "https://www.twitch.tv/demochannel/videos");
  await snap(page, "4-channel-link");
});

const CHANNEL = "https://www.twitch.tv/demochannel";
function liveDetected(canClipLive: boolean) {
  return { detail: {
    code: "LIVE_STREAM_DETECTED", message: "DemoChannel is live right now.",
    live: { platform: "twitch", channel: "DemoChannel", channel_url: CHANNEL, title: "Demo stream", elapsed_seconds: 5400 },
    can_clip_live: canClipLive, max_window_seconds: canClipLive ? 10800 : 7200, default_window_seconds: 1800, follow_interval_seconds: 1800,
  } };
}

test("a live channel pasted on Pro: Creator offered with its price, then unlocked after checkout", async ({ page }) => {
  let upgraded = false;
  await mockApp(page, () => (upgraded ? creator : pro));
  await page.route("**/api/feature-flags", (route) => route.fulfill({ json: { flags: { live_clipping: true } } }));
  await page.route("**/api/tasks/source-check", (route) => route.fulfill({ status: 422, json: liveDetected(upgraded) }));
  await page.route("**/api/billing/upgrade-preview", (route) => route.fulfill({ json: {
    preview: { plan: "scale", interval: "month", prorated_amount: 1403, currency: "usd" },
  } }));
  let checkout: Record<string, unknown> | null = null;
  await page.route("**/api/billing/checkout", (route) => {
    checkout = route.request().postDataJSON();
    return route.fulfill({ json: { url: "/?resume=generation&billing=upgraded" } });
  });

  await page.goto("/");
  await page.getByRole("textbox").first().fill(CHANNEL);

  const upsell = page.getByTestId("live-upsell");
  await expect(page.getByTestId("live-stream-panel")).toContainText("DemoChannel is live");
  await expect(upsell.getByTestId("live-prorated")).toContainText("$14.03");
  await expect(upsell.getByRole("link", { name: /past broadcast/ })).toHaveAttribute("href", `${CHANNEL}/videos`);
  await snap(page, "5-live-pro-offer");

  await upsell.getByRole("button", { name: "Upgrade to Creator to clip DemoChannel live" }).click();
  await page.waitForURL(/resume=generation/, { waitUntil: "commit" });
  expect(checkout).toMatchObject({ plan: "scale", interval: "month", return_to: "/?resume=generation" });
  await expect(page.getByRole("textbox").first()).toHaveValue(CHANNEL);
  upgraded = true;
  await expect(page.getByTestId("resume-banner")).toHaveAttribute("data-state", "ready");
  await expect(page.getByTestId("resume-banner")).toContainText("Your stream link is back in the box");
  await expect(page.getByRole("combobox", { name: "Clip the last" })).toBeVisible();
  await snap(page, "6-live-unlocked");
});

test("a live channel pasted on Creator shows the live controls before Generate", async ({ page }) => {
  await mockApp(page, () => creator);
  await page.route("**/api/feature-flags", (route) => route.fulfill({ json: { flags: { live_clipping: true } } }));
  await page.route("**/api/tasks/source-check", (route) => route.fulfill({ status: 422, json: liveDetected(true) }));
  await page.goto("/");
  await page.getByRole("textbox").first().fill(CHANNEL);
  await expect(page.getByRole("combobox", { name: "Clip the last" })).toBeVisible();
  await expect(page.getByRole("switch", { name: "Keep clipping until it ends" })).toBeVisible();
  await expect(page.getByTestId("live-upsell")).toHaveCount(0);
});
