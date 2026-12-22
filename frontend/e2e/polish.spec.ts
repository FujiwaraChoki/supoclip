import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { LOCALE_COOKIE, locales } from "../src/i18n/config";

const generation = { id: "one", user_id: "user", source_title: "A conversation worth sharing", source_type: "youtube", status: "completed", clips_count: 1, created_at: "2026-09-16T10:00:00Z", updated_at: "2026-09-16T10:00:00Z" };
const clip = { id: "clip", filename: "clip.mp4", clip_order: 1, duration: 12, start_time: "00:10", end_time: "00:22", text: "A clear idea deserves a clear explanation.", video_url: "/tasks/one/clips/clip/file", relevance_score: 0.8, virality_score: 75 };

test.beforeEach(async ({ page }) => {
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/fonts/TikTokSans-Regular", route => route.fulfill({ path: "../backend/fonts/TikTokSans-Regular.ttf", contentType: "font/ttf" }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/caption-templates**", (route) => route.fulfill({ json: { templates: [{ id: "default", name: "Default", description: "Word captions" }] } }));
  await page.route("**/api/tasks/one", (route) => route.fulfill({ json: generation }));
  await page.route("**/api/tasks/one/clips", (route) => route.fulfill({ json: { clips: [clip] } }));
  await page.route("**/api/tasks/one/clips/clip/file**", (route) => route.fulfill({ status: 404 }));
  // Workflows stay off unless a test turns them on, so the classic composer is what these tests see.
  await page.route("**/api/tasks/workflows", (route) => route.fulfill({ json: { enabled: false, workflows: [], topic_max_chars: 120, instructions_max_chars: 500 } }));
});

const workflowsInfo = {
  enabled: true,
  workflows: [
    { id: "highlights", available: true, min_source_seconds: 0 },
    { id: "series", available: true, min_source_seconds: 120, part_count: { min: 2, max: 10 }, lengths: { auto: [45, 150], short: [30, 60], medium: [45, 90], long: [90, 175] } },
    { id: "topic", available: true, min_source_seconds: 60 },
    { id: "recap", available: true, min_source_seconds: 180, lengths: { auto: null, short: 45, medium: 75, long: 120 } },
    { id: "trailer", available: true, min_source_seconds: 180, lengths: { auto: 30, short: 20, medium: 40, long: 60 } },
  ],
  topic_max_chars: 120,
  instructions_max_chars: 500,
};

test("full-frame framing can be selected and submitted on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
  await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/tasks/create", async route => {
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: "one" } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /^Clip options:/ }).click();
  await page.getByRole("tab", { name: /Framing/ }).click();
  const option = page.getByRole("radio", { name: /Full frame 9:16/ });
  await option.click();
  await expect(option).toHaveAttribute("aria-checked", "true");
  await page.screenshot({ path: "test-results/full-frame-framing-mobile.png" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.keyboard.press("Escape");
  await page.getByPlaceholder("Paste a video link").fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await page.getByRole("button", { name: "Generate clips", exact: true }).click();
  await expect(page).toHaveURL(/\/tasks\/one$/);
  expect(submitted?.output_format).toBe("vertical_fit");
});


test("a duplicate submission opens the generation already in progress", async ({ page }) => {
  await page.route("**/api/tasks/one", route => route.fulfill({ json: { ...generation, status: "processing", clips_count: 0 } }));
  await page.route("**/api/tasks/one/clips", route => route.fulfill({ json: { clips: [] } }));
  await page.route("**/api/tasks/one/progress", route => route.fulfill({ status: 503 }));
  await page.goto("/tasks/one?already=1");
  await expect(page.getByText("This video is already being processed.")).toBeVisible();
  await page.screenshot({ path: "test-results/already-processing.png" });
  await page.goto("/tasks/one");
  await expect(page.getByText("This video is already being processed.")).toHaveCount(0);
});

test("a finished result leads with Download and Edit, not its status", async ({ page }) => {
  await page.goto("/tasks/one");
  await expect(page.getByRole("heading", { name: generation.source_title })).toBeVisible();
  await expect(page.getByText("Completed", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Edit", exact: true })).toHaveAttribute("href", "/tasks/one/edit?clip=clip");
  await expect(page.getByPlaceholder("Start trim (sec)")).toHaveCount(0);
  await expect(page.getByRole("tablist")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download all" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Open Editor" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download format", exact: true })).toBeVisible();
  await page.screenshot({ path: "test-results/results-polish.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("link", { name: "Edit", exact: true })).toBeInViewport();
  await expect(page.getByRole("button", { name: "Download Clip 1", exact: true })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("a single result plays in place and downloads the chosen format once", async ({ page }) => {
  const presets: string[] = [];
  await page.route("**/api/tasks/one/clips/clip/file**", route => route.fulfill({ path: "public/clips/podcast-1.mp4", contentType: "video/mp4" }));
  await page.route("**/api/tasks/one/clips/clip/exports", route => {
    presets.push(route.request().postDataJSON().preset);
    return route.fulfill({ json: { id: "export", status: "succeeded" } });
  });
  await page.route("**/api/tasks/one/clips/clip/exports/export/file", route => route.fulfill({ contentType: "video/mp4", body: "export" }));
  await page.goto("/tasks/one");
  const article = page.getByRole("article");
  await expect(article.locator("video")).toHaveCount(0);
  await article.getByRole("button", { name: "Play Clip 1" }).click();
  await expect.poll(() => article.locator("video[controls]").evaluate((video: HTMLVideoElement) => video.currentTime)).toBeGreaterThan(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await article.getByRole("button", { name: "Download format", exact: true }).click();
  const exported = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "For Reels" }).click();
  expect((await exported).suggestedFilename()).toBe("clip_reels.mp4");
  const original = page.waitForEvent("download");
  await article.getByRole("button", { name: "Download Clip 1" }).click();
  expect((await original).suggestedFilename()).toBe("clip.mp4");
  expect(presets).toEqual(["reels"]);
});

test("a phone opens a clip directly and keeps feedback in the account menu", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const clips = [{ ...clip, hook_title: "First" }, { ...clip, id: "second", clip_order: 2, hook_title: "Second" }];
  await page.route("**/api/tasks/one/clips", route => route.fulfill({ json: { clips } }));
  await page.goto("/tasks/one");
  await page.getByRole("button", { name: "Preview Second" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Second" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Download", exact: true })).toBeInViewport();
  await expect(dialog.getByRole("button", { name: "Copy clip link" })).toBeInViewport();
  await dialog.getByRole("button", { name: "Download format" }).click();
  await expect(page.getByRole("menuitem", { name: "For Reels" })).toBeInViewport();
  await page.keyboard.press("Escape");
  await expect(dialog.getByRole("heading", { name: "Second" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Close", exact: true })).toBeInViewport();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page.getByRole("article")).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Download all" })).toBeVisible();
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Send Feedback" }).click();
  await expect(page.getByRole("dialog", { name: "Send Feedback" })).toBeInViewport();
});

test("a phone keeps the clip actions clear and secondary details available", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.route("**/api/tasks/one/clips", route => route.fulfill({ json: {
    clips: [{ ...clip, hook_title: "The value of a clear explanation", reasoning: "A complete thought.",
      hook_score: 20, engagement_score: 18, value_score: 18, shareability_score: 19 }],
  } }));
  await page.goto("/tasks/one");
  const result = page.getByRole("article");
  const menu = result.getByRole("button", { name: "Download format", exact: true });
  await expect(menu).toBeVisible();
  await expect.poll(() => menu.evaluate(node => {
    const rect = node.getBoundingClientRect();
    return node.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
  })).toBe(true);
  await expect(result.getByRole("img", { name: "Virality score 75/100" })).toBeInViewport();
  await expect(result.getByRole("button", { name: /Virality score/ })).toHaveCount(0);
  await expect(result.getByRole("button", { name: "Copy transcript" })).not.toBeVisible();
  await result.getByRole("button", { name: "Transcript", exact: true }).click();
  await expect(result.getByRole("button", { name: "Copy transcript" })).toBeVisible();
  await expect(result.getByText("A complete thought.")).not.toBeVisible();
  await result.getByText("Why this moment").click();
  await expect(result.getByText("A complete thought.")).toBeVisible();
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menuitem", { name: "Delete clip", exact: true }).click();
  await expect(page.getByText("Delete Clip", { exact: true })).toBeVisible();
});

test("generation list refreshes active jobs without losing selection", async ({ page }) => {
  let reads = 0;
  await page.route(/\/api\/tasks\/?(\?.*)?$/, (route) => route.fulfill({ json: { tasks: [{ ...generation, status: ++reads === 1 ? "processing" : "completed" }] } }));
  await page.goto("/list");
  await expect(page.getByText("Processing", { exact: true })).toBeVisible();
  await page.getByRole("checkbox").last().check();
  await expect(page.getByText("Completed", { exact: true })).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("checkbox").last()).toBeChecked();
});




test("task completion retries a transient clip-read failure", async ({ page }) => {
  let taskReads = 0;
  let clipReads = 0;
  await page.route("**/api/tasks/one", route => route.fulfill({ json: { ...generation, status: ++taskReads === 1 ? "processing" : "completed" } }));
  await page.route("**/api/tasks/one/clips", route => {
    clipReads++;
    if (clipReads === 2) return route.fulfill({ status: 503, json: { detail: "Temporary clip lookup failure" } });
    return route.fulfill({ json: { clips: clipReads === 1 ? [] : [clip] } });
  });
  await page.route("**/api/tasks/one/progress", route => route.fulfill({ status: 503 }));
  await page.goto("/tasks/one");
  await expect(page.getByRole("link", { name: "Edit", exact: true })).toHaveAttribute("href", "/tasks/one/edit?clip=clip", { timeout: 15_000 });
  expect(taskReads).toBeGreaterThanOrEqual(3);
  expect(clipReads).toBeGreaterThanOrEqual(3);
  await expect(page.getByRole("heading", { name: "Something went wrong" })).toHaveCount(0);
});


test("signed-out settings displays the sign-in gate without loading preferences", async ({ page }) => {
  let preferenceReads = 0;
  await page.route("**/api/auth/get-session**", route => route.fulfill({ json: null }));
  await page.route("**/api/preferences", route => {
    preferenceReads++;
    return route.fulfill({ status: 401, json: { error: "Unauthorized" } });
  });
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Sign In Required" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Sign In", exact: true })).toHaveAttribute("href", "/sign-in");
  await expect(page.getByRole("button", { name: /save preferences/i })).toHaveCount(0);
  expect(preferenceReads).toBe(0);
});

test("signed-in settings waits for preferences before showing the form", async ({ page }) => {
  let finish!: () => void;
  let started!: () => void;
  const pending = new Promise<void>(resolve => finish = resolve);
  const loading = new Promise<void>(resolve => started = resolve);
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route("**/api/preferences", async route => {
    started();
    await pending;
    await route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } });
  });
  await page.goto("/settings");
  await loading;
  await expect(page.getByRole("button", { name: /save preferences/i })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Sign In Required" })).toHaveCount(0);
  finish();
  await expect(page.getByRole("heading", { name: "Caption defaults" })).toBeVisible();
  // Nothing to save until a preference changes.
  await expect(page.getByRole("button", { name: /save preferences/i })).toHaveCount(0);
  await page.getByRole("switch").first().click();
  await expect(page.getByRole("button", { name: /save preferences/i })).toBeVisible();
});

test("self-hosted settings credits the original SupoClip project", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route("**/api/preferences", route => route.fulfill({
    json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true },
  }));

  await page.goto("/settings");
  const about = page.locator("section").filter({ has: page.getByRole("heading", { name: "About", exact: true }) });
  await expect(about.getByText("Based on SupoClip.")).toBeVisible();
  await expect(about.getByRole("link", { name: "Original repository" })).toHaveAttribute("href", "https://github.com/FujiwaraChoki/supoclip");
  await expect(about.getByRole("link", { name: "supoclip.com" })).toHaveAttribute("href", "https://www.supoclip.com");
  await about.screenshot({ path: testInfo.outputPath("settings-about.png") });
});

test("font info stays open in a real selector and preserves the selected font", async ({ page }) => {
  await page.route("**/api/fonts", route => route.fulfill({ json: { fonts: [
    { name: "TikTokSans-Regular", display_name: "TikTok Sans Regular", scope: "system", supported_languages: ["en", "pt", "es", "fr", "de", "it", "pl", "tr", "vi", "el", "ru", "uk", "af"] },
    { name: "custom", display_name: "Custom Font", scope: "user", supported_languages: ["hi"] },
  ] } }));
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route("**/api/preferences", route => route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } }));
  await page.goto("/settings");
  await expect(page.getByRole("combobox", { name: "Language", exact: true })).toBeVisible();
  const selector = page.getByRole("combobox", { name: "Font", exact: true });
  await selector.click();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("button", { name: "Language support for TikTok Sans Regular" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "TikTok Sans Regular: language support" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("option", { name: "TikTok Sans Regular", exact: true })).toHaveAttribute("data-state", "checked");
  await page.getByRole("button", { name: "Language support for Custom Font" }).click();
  await expect(page.getByRole("heading", { name: "Custom Font: language support" })).toBeVisible();
  await expect(page.getByText(/^Supported:\s*Hindi$/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "Custom Font: language support" })).toHaveCount(0);
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.getByRole("option", { name: "Custom Font", exact: true }).click();
  await expect(selector).toHaveText("Custom Font");
  await expect(page.getByRole("button", { name: /save preferences/i })).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await selector.click();
  await page.getByRole("button", { name: "Language support for TikTok Sans Regular" }).click();
  await expect(page.getByRole("heading", { name: "TikTok Sans Regular: language support" })).toBeVisible();
  await page.screenshot({ path: "test-results/font-language-info.png" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

for (const path of ["/", "/tasks/one"]) {
  test(`font info works inside caption controls at ${path}`, async ({ page }) => {
    await page.route("**/api/fonts", route => route.fulfill({ json: { fonts: [
      { name: "Inter", display_name: "Inter", scope: "system", supported_languages: ["en", "pt"] },
    ] } }));
    await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
    await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
    await page.goto(path);
    if (path === "/") {
      await page.getByRole("button", { name: /^Clip options:/ }).click();
      await page.getByRole("tab", { name: /Captions/ }).click();
      await page.getByRole("button", { name: "Customize", exact: true }).click();
    } else {
      await page.getByRole("button", { name: "More actions", exact: true }).click();
      await page.getByRole("menuitem", { name: "Change caption style", exact: true }).click();
    }
    if (path !== "/") await page.getByText("Font, size and color").click();
    await page.getByRole("combobox").first().click();
    await page.getByRole("button", { name: "Language support for Inter" }).click();
    await expect(page.getByRole("heading", { name: "Inter: language support" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("listbox")).toBeVisible();
    await page.getByRole("option", { name: "Inter", exact: true }).click();
    await expect(page.getByRole("combobox").first()).toHaveText("Inter");
  });
}


test("signed-out pages hydrate consistently after the shared session resolves", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/auth/get-session**", route => route.fulfill({ json: null }));
  for (const path of ["/list", "/settings", "/settings/api-keys"]) {
    await page.goto(path);
    await expect(page.getByRole("link", { name: "Sign In", exact: true })).toBeVisible();
  }
  expect(errors).toEqual([]);
});


test("API keys require verification while existing keys remain manageable", async ({ page }) => {
  let verified = false;
  let created = false;
  await page.route("**/api/auth/get-session**", route => route.fulfill({ json: {
    session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" },
    user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: verified },
  } }));
  await page.route("**/api/api-keys", route => {
    if (route.request().method() === "POST") {
      created = true;
      return route.fulfill({ json: { api_key: { id: "new", key: "sk_once-only" } } });
    }
    return route.fulfill({ json: { api_keys: [{ id: "old", name: "Existing integration", key_prefix: "sk_existing", revoked: false, created_at: null, last_used_at: null }] } });
  });
  await page.route("**/api/auth/send-verification-email", route => route.fulfill({ json: { status: true } }));
  await page.goto("/settings/api-keys");
  await expect(page.getByRole("button", { name: "Create key", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Revoke", exact: true })).toBeEnabled();
  await page.screenshot({ path: "test-results/api-keys-verification-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("button", { name: "Send verification email" })).toBeVisible();
  await page.screenshot({ path: "test-results/api-keys-verification-mobile.png", fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole("button", { name: "Send verification email" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Verification email requested" })).toBeVisible();
  expect(created).toBe(false);
  verified = true;
  await page.getByRole("button", { name: "I have verified my email" }).click();
  await expect(page.getByRole("button", { name: "Create key", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "Create key", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Create an API key" });
  await dialog.getByRole("textbox", { name: "Name" }).fill("Example integration");
  await dialog.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByText("sk_once-only", { exact: true })).toBeVisible();
  expect(created).toBe(true);
});

for (const width of [390, 1280]) {
  test(`clip length is remembered and sent with generation at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
    await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
    await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
    await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
    let preference = "medium";
    await page.route("**/api/preferences", async route => {
      if (route.request().method() === "PATCH") preference = route.request().postDataJSON().clipLength;
      await route.fulfill({ json: { clipLength: preference } });
    });
    let submitted: Record<string, unknown> | undefined;
    await page.route("**/api/tasks/create", async route => {
      submitted = route.request().postDataJSON();
      await route.fulfill({ json: { task_id: "one" } });
    });
    await page.goto("/");
    const picker = page.getByRole("button", { name: /^Clip options:/ });
    await expect(picker).toContainText("Medium (30–60s)");
    await picker.click();
    await page.getByRole("radio", { name: "Long (1–2 min)", exact: true }).click();
    await expect(page.getByRole("radio", { name: "Long (1–2 min)", exact: true })).toHaveAttribute("aria-checked", "true");
    await expect.poll(() => preference).toBe("long");
    await page.screenshot({ path: `test-results/clip-length-${width}.png` });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.keyboard.press("Escape");
    await page.reload();
    await expect(picker).toContainText("Long (1–2 min)");
    await page.getByPlaceholder("Paste a video link").fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    await page.getByRole("button", { name: "Generate clips", exact: true }).click();
    await expect(page).toHaveURL(/\/tasks\/one$/);
    expect(submitted?.clip_length).toBe("long");
  });
}

for (const clipLength of ["auto", "long"]) {
  test(`composer keeps every action labelled and in reach with ${clipLength} clip length`, async ({ page }) => {
    await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
    await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
    await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
    await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
    await page.route("**/api/preferences", route => route.fulfill({ json: { clipLength } }));
    // Widest composer: the server offers B-roll and it is switched on.
    await page.route("**/api/broll/status", route => route.fulfill({ json: { configured: true, provider: "pexels" } }));
    await page.goto("/");
    await page.getByRole("button", { name: /^Clip options:/ }).click();
    await page.getByRole("button", { name: /More tools/ }).click();
    await page.getByRole("tab", { name: /B-roll/ }).click();
    await page.getByRole("switch", { name: "B-roll" }).click();
    await page.keyboard.press("Escape");
    const submit = page.getByRole("button", { name: "Generate clips", exact: true });
    const upload = page.getByRole("button", { name: "Upload a video file", exact: true });
    await expect(page.getByRole("button", { name: /^Clip options:/ })).toContainText(clipLength === "auto" ? "Auto length" : "Long (1–2 min)");
    for (const width of [320, 390, 768, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      for (const url of ["", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"]) {
        await page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true }).fill(url);
        const buttonBox = await submit.boundingBox();
        const uploadBox = await upload.boundingBox();
        expect(buttonBox).not.toBeNull();
        expect(uploadBox).not.toBeNull();
        const settingsBox = await page.getByRole("button", { name: /^Clip options:/ }).boundingBox();
        expect(Math.abs(settingsBox!.y - uploadBox!.y)).toBeLessThanOrEqual(4);
        await expect(submit).toHaveText("Generate clips");
        if (width < 640) {
          // Phones give the main action its own full-width row.
          expect(buttonBox!.y).toBeGreaterThan(uploadBox!.y + uploadBox!.height);
          expect(buttonBox!.width).toBeGreaterThan(width * 0.75);
        } else {
          expect(Math.abs(buttonBox!.y - uploadBox!.y)).toBeLessThanOrEqual(4);
          expect(buttonBox!.x).toBeGreaterThan(settingsBox!.x + settingsBox!.width);
        }
        await expect(submit).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      }
      if (width === 390 || width === 1280) {
        await page.screenshot({ path: `test-results/submit-layout-${clipLength}-${width}.png`, fullPage: true });
      }
    }
  });
}

test("captions turn off from the caption style menu and the composer stays on one row", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
  await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
  await page.route("**/api/preferences", route => route.fulfill({ json: { clipLength: "long" } }));
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/tasks/create", async route => {
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: "one" } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /^Clip options:/ }).click();
  await page.getByRole("tab", { name: /Captions/ }).click();
  await page.getByRole("switch", { name: "Captions", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: /^Clip options:/ })).toContainText("No captions");
  await page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true }).fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  const submit = page.getByRole("button", { name: "Generate clips", exact: true });
  const uploadBox = await page.getByRole("button", { name: "Upload a video file", exact: true }).boundingBox();
  expect(Math.abs((await submit.boundingBox())!.y - uploadBox!.y)).toBeLessThanOrEqual(4);
  await submit.click();
  await expect(page).toHaveURL(/\/tasks\/one$/);
  expect(submitted?.add_subtitles).toBe(false);
});

for (const width of [390, 1280]) {
  test(`workflow picker sends a series and a topic search at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route("**/api/tasks/workflows", route => route.fulfill({ json: workflowsInfo }));
    await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
    await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
    await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
    await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
    await page.route("**/api/broll/status", route => route.fulfill({ json: { configured: true, provider: "pexels" } }));
    let preferenceSaved = false;
    await page.route("**/api/preferences", async route => {
      // The saved clip length stays out of it; remembered create settings are separate.
      if (route.request().method() === "PATCH" && route.request().postDataJSON()?.clipLength !== undefined) preferenceSaved = true;
      await route.fulfill({ json: { clipLength: "medium" } });
    });
    const submitted: Record<string, unknown>[] = [];
    await page.route("**/api/tasks/create", async route => {
      submitted.push(route.request().postDataJSON());
      await route.fulfill({ json: { task_id: "one" } });
    });

    await page.goto("/");
    const picker = page.getByRole("radiogroup", { name: "What do you want to make?" });
    await expect(picker).toBeVisible();
    await page.getByRole("button", { name: /^Clip options:/ }).click();
    await page.getByRole("button", { name: /More tools/ }).click();
    await page.getByRole("tab", { name: /B-roll/ }).click();
    await page.getByRole("switch", { name: "B-roll" }).click();
    await page.keyboard.press("Escape");
    await page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true }).fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    const submitBox = await page.getByRole("button", { name: "Generate clips", exact: true }).boundingBox();
    const uploadBox = await page.getByRole("button", { name: "Upload a video file", exact: true }).boundingBox();
    // Highlights keeps the one-row desktop composer with the instructions chip added.
    if (width >= 1280) expect(Math.abs(submitBox!.y - uploadBox!.y)).toBeLessThanOrEqual(4);
    await page.getByRole("radio", { name: /Series/ }).click();
    await page.getByRole("button", { name: /^Clip options:/ }).click();
    await page.getByRole("tab", { name: /Number of parts/ }).click();
    await page.getByRole("radio", { name: "4 parts", exact: true }).click();
    await page.getByRole("tab", { name: /Part length/ }).click();
    await page.getByRole("radio", { name: "Short (30–60s)", exact: true }).click();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Instructions", exact: true }).click();
    await page.getByRole("textbox", { name: "Instructions", exact: true }).fill("Focus on the story about the first startup");
    await page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true }).fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/workflow-series-${width}.png`, fullPage: true });
    await page.getByRole("button", { name: "Generate series", exact: true }).click();
    await expect(page).toHaveURL(/\/tasks\/one$/);
    expect(submitted[0]?.workflow).toBe("series");
    expect(submitted[0]?.workflow_options).toEqual({ part_count: 4 });
    expect(submitted[0]?.instructions).toBe("Focus on the story about the first startup");
    expect(submitted[0]?.clip_length).toBe("short");
    expect(preferenceSaved).toBe(false);

    await page.goto("/?workflow=topic");
    await expect(page.getByRole("radio", { name: /Topic/ })).toHaveAttribute("aria-checked", "true");
    await expect(page).toHaveURL(/\/$/);
    await page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true }).fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    await expect(page.getByRole("button", { name: "Find moments", exact: true })).toBeDisabled();
    await page.getByLabel("Topic", { exact: true }).fill("building a business");
    await page.screenshot({ path: `test-results/workflow-topic-${width}.png`, fullPage: true });
    await page.getByRole("button", { name: "Find moments", exact: true }).click();
    await expect(page).toHaveURL(/\/tasks\/one$/);
    expect(submitted[1]?.workflow).toBe("topic");
    expect(submitted[1]?.workflow_options).toEqual({ topic: "building a business" });
    expect(submitted[1]?.clip_length).toBe("medium");
  });
}

test("a request pasted with the link becomes instructions and suggests the matching workflow", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.route("**/api/tasks/workflows", route => route.fulfill({ json: workflowsInfo }));
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/announcements**", route => route.fulfill({ json: { announcements: [] } }));
  await page.route("**/api/service-status/video-downloads", route => route.fulfill({ json: { component: { status: "operational" } } }));
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/tasks/create", async route => {
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: "one" } });
  });
  await page.goto("/");
  const url = page.getByLabel("YouTube, Twitch, or Kick URL", { exact: true });
  await url.fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ make a short recap of the money advice");
  await url.blur();
  await expect(url).toHaveValue("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await expect(page.getByRole("textbox", { name: "Instructions", exact: true })).toHaveValue("make a short recap of the money advice");
  await expect(page.getByRole("radio", { name: /Highlights/ })).toHaveAttribute("aria-checked", "true");
  await page.screenshot({ path: "test-results/workflow-url-rescue.png" });
  await page.getByRole("button", { name: "Make a recap instead?", exact: true }).click();
  await expect(page.getByRole("radio", { name: /Recap/ })).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "Make recap", exact: true }).click();
  await expect(page).toHaveURL(/\/tasks\/one$/);
  expect(submitted?.workflow).toBe("recap");
  expect(submitted?.workflow_options).toBeUndefined();
  expect(submitted?.instructions).toBe("make a short recap of the money advice");
});

test("results resume the right draft and guard edits from a bulk restyle", async ({ page }, info) => {
  const pending = { ...clip, id: "two", clip_order: 2, editor_status: "draft" };
  const saved = { ...clip, id: "three", clip_order: 3, editor_status: "edited" };
  const other = { ...clip, id: "four", clip_order: 4, review_status: "kept" };
  let submitted: unknown;
  await page.route("**/api/preferences/studio", route => route.fulfill({ json: {} }));
  await page.route("**/api/tasks/one/restyle", route => {
    submitted = route.request().postDataJSON();
    return route.fulfill({ json: { queued: ["four"], skipped: [] } });
  });
  await page.route("**/api/tasks/one", route => route.fulfill({ json: { ...generation, clips: [clip, pending, saved, other] } }));
  await page.goto("/tasks/one");
  await expect(page.getByRole("link", { name: "Resume draft" })).toHaveAttribute("href", "/tasks/one/edit?clip=two");
  await expect(page.getByText(/Downloads and shared links use the last saved video/)).toBeVisible();
  await page.getByRole("button", { name: "More actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Change caption style" }).click();
  const panel = page.getByRole("dialog", { name: "Change caption style" });
  await expect(panel.getByRole("checkbox", { name: "Clip 2" })).toBeDisabled();
  await expect(panel.getByRole("checkbox", { name: "Clip 3" })).toBeDisabled();
  await expect(panel.getByRole("checkbox", { name: "Clip 2" })).not.toBeChecked();
  await expect(panel.getByRole("checkbox", { name: "Clip 4" })).toBeChecked();
  await expect(panel.getByRole("button", { name: "Select all" })).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "Update 2 clips" })).toBeEnabled();
  await panel.getByRole("checkbox", { name: "Clip 1" }).uncheck();
  await panel.getByText("Font, size and color").click();
  await panel.getByRole("button", { name: "Top", exact: true }).click();
  await expect(panel.getByLabel("Caption preview")).toBeVisible();
  await expect.poll(() => panel.getByLabel("Caption preview").evaluate(canvas => {
    const node = canvas as HTMLCanvasElement;
    return node.getContext("2d")!.getImageData(0, 0, node.width, node.height).data.some(v => v !== 0);
  })).toBe(true);
  await page.screenshot({ path: info.outputPath("restyle.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("button", { name: "Top", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.screenshot({ path: info.outputPath("restyle-mobile.png") });
  await panel.getByRole("button", { name: "Update 1 clip" }).click();
  await expect.poll(() => submitted).toMatchObject({ clip_ids: ["four"], caption_position: .23 });
  await expect(panel).not.toBeVisible();
});

test("results refresh the saved rendition after a background save", async ({ page }) => {
  let ready = false;
  await page.route("**/api/tasks/one", route => route.fulfill({ json: {
    ...generation,
    clips: [{ ...clip, media_version: ready ? "second" : "first", editor_status: ready ? "edited" : "saving" }],
  } }));
  await page.route("**/api/tasks/one/clips/clip/file**", route => route.abort());
  const updated = page.waitForRequest(/clip\/file\?v=second/);
  await page.goto("/tasks/one");
  await expect(page.getByText(/Saving video… Downloads/)).toBeVisible();
  ready = true;
  await expect(page.getByText("Edited", { exact: true })).toBeVisible({ timeout: 10_000 });
  await page.getByRole("button", { name: "Preview Clip 1" }).click();
  await updated;
  await page.keyboard.press("Escape");
  await expect(page.getByText(/Saving video… Downloads/)).toHaveCount(0);
});

test("a background save failure sends the owner to the right draft without swapping the video", async ({ page }) => {
  let failed = false;
  const data = { ...clip, id: "two", video_url: "/tasks/one/clips/two/file", clip_order: 2, media_version: "previous" };
  await page.route("**/api/tasks/one", route => route.fulfill({ json: {
    ...generation, clips: [clip, { ...data, editor_status: failed ? "failed" : "saving" }],
  } }));
  const versions = new Set<string | null>();
  await page.route("**/api/tasks/one/clips/two/file**", route => {
    versions.add(new URL(route.request().url()).searchParams.get("v"));
    return route.abort();
  });
  await page.goto("/tasks/one");
  await expect(page.getByText(/Saving video… Downloads/)).toBeVisible();
  failed = true;
  await expect(page.getByText(/The video couldn’t be saved. Your draft is safe/)).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("link", { name: "Open draft to retry" })).toHaveAttribute("href", "/tasks/one/edit?clip=two");
  await expect(page.getByRole("link", { name: "Resume draft" })).toHaveCount(0);
  await expect(page.getByText("Save failed", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Preview Clip 2" }).click();
  await expect.poll(() => [...versions]).toEqual(["previous"]);
});

test("a single failed video has one visible retry link beside Download on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/tasks/one", route => route.fulfill({ json: {
    ...generation, clips: [{ ...clip, editor_status: "failed" }],
  } }));
  await page.goto("/tasks/one");
  const retry = page.getByRole("link", { name: "Open draft to retry" });
  await expect(retry).toBeInViewport();
  await expect(retry).toHaveAttribute("href", "/tasks/one/edit?clip=clip");
  await expect(page.locator('a[href*="/tasks/one/edit"]')).toHaveCount(1);
  await expect(page.getByRole("article").getByRole("button", { name: /^Download / }).first()).toBeInViewport();
});

test("searching an older transcript highlights text without guessing the clock", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.route("**/api/tasks/one/moments", route => route.fulfill({ json: {
    words: [], transcript: "A clear idea. Another clear\nidea.", available: [[2, 48]],
    min_seconds: 1, max_seconds: 180, duration: 90,
  } }));
  await page.goto("/tasks/one");
  await page.getByRole("button", { name: "More actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Find a moment" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Start", { exact: true }).fill("0:08.5");
  await dialog.getByRole("searchbox").fill("clear idea");
  await expect(dialog.locator("mark")).toHaveText("clear idea");
  await dialog.getByRole("button", { name: "Next match" }).click();
  await expect(dialog.getByText("2 / 2")).toBeVisible();
  await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue("0:08.5");
  await expect(dialog.getByRole("button", { name: /Select match/ })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Create clip" })).toBeEnabled();
});

test("retrying a failed moment keeps the search and precise selection without reloading the source", async ({ page }) => {
  let reads = 0;
  const attempts: { start: number; end: number; request_id: string }[] = [];
  await page.route("**/api/tasks/one/moments", route => {
    if (route.request().method() === "GET") {
      reads++;
      return route.fulfill({ json: {
        words: [], transcript: "A clear idea.", available: [[0, 48]],
        min_seconds: 1, max_seconds: 180, duration: 48,
      } });
    }
    attempts.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: {
      id: "attempt", status: "queued", progress: 0, start: 8.25, end: 11.9,
    } });
  });
  await page.route("**/api/tasks/one/moments/attempt", route => route.fulfill({ json: attempts.length === 1
    ? { id: "attempt", status: "failed", start: 8.25, end: 11.9 }
    : { id: "attempt", status: "completed", clip_id: "chosen", progress: 100 } }));
  await page.goto("/tasks/one");
  await page.getByRole("button", { name: "More actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Find a moment" }).click();
  const dialog = page.getByRole("dialog");
  const search = dialog.getByRole("searchbox");
  const start = dialog.getByLabel("Start", { exact: true });
  const end = dialog.getByLabel("End", { exact: true });
  const create = dialog.getByRole("button", { name: "Create clip" });
  await search.fill("idea");
  await start.fill("0:08.25");
  await end.fill("0:11.9");
  await create.click();
  await expect(dialog.getByRole("alert")).toContainText("Your existing clips are safe");
  await expect(search).toHaveValue("idea");
  await expect(start).toHaveValue("0:08.25");
  await expect(end).toHaveValue("0:11.9");
  await dialog.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("link", { name: "Edit new clip" })).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[1]).toMatchObject({ start: 8.25, end: 11.9 });
  expect(attempts[0].request_id).not.toBe(attempts[1].request_id);
  expect(reads).toBe(1);
});

test("refreshing expired footage keeps the selected time visible for adjustment", async ({ page }) => {
  let reads = 0;
  await page.route("**/api/tasks/one/moments", route => {
    if (route.request().method() === "POST") return route.fulfill({ status: 409 });
    return route.fulfill({ json: {
      words: [], transcript: "A clear idea.", available: [[++reads === 1 ? 0 : 10, 48]],
      min_seconds: 1, max_seconds: 180, duration: 48,
    } });
  });
  await page.goto("/tasks/one");
  await page.getByRole("button", { name: "More actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Find a moment" }).click();
  const dialog = page.getByRole("dialog");
  const start = dialog.getByLabel("Start", { exact: true });
  const create = dialog.getByRole("button", { name: "Create clip" });
  await start.fill("0:08.25");
  await create.click();
  await expect(dialog.getByRole("alert")).toContainText("no longer available");
  await expect(create).toBeDisabled();
  await dialog.getByRole("button", { name: "Reload" }).click();
  await expect(dialog.getByText(/within one available passage/)).toBeVisible();
  await expect(start).toHaveValue("0:08.25");
  await expect(create).toBeDisabled();
  await dialog.getByRole("button", { name: "Use 0:10 – 0:30" }).click();
  await expect(start).toHaveValue("0:10");
  await expect(dialog.getByLabel("End", { exact: true })).toHaveValue("0:30");
  await expect(create).toBeEnabled();
  expect(reads).toBe(2);
});

test("returning to results follows the running clip without opening the source", async ({ page }) => {
  let finished = false;
  let catalog = 0;
  const job = { id: "progress", status: "rendering", progress: 36, start: 2, end: 12 };
  const added = { ...clip, id: "custom", hook_title: "Another moment", clip_order: 2 };
  await page.route("**/api/tasks/one", route => route.fulfill({ json: {
    ...generation, clips: finished ? [clip, added] : [clip], active_moment: finished ? null : job,
  } }));
  await page.route("**/api/tasks/one/moments", route => { catalog++; return route.abort(); });
  await page.route("**/api/tasks/one/moments/progress", route => route.fulfill({ json: finished
    ? { ...job, status: "completed", progress: 100, clip_id: added.id } : job }));
  await page.goto("/tasks/one");
  await expect(page.getByText("Creating your clip · 36%")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Creating your clip · 36%")).toBeVisible();
  finished = true;
  await expect(page.getByRole("link", { name: "Edit new clip" })).toHaveAttribute("href", "/tasks/one/edit?clip=custom");
  await expect(page.getByRole("heading", { name: "Another moment" })).toBeVisible();
  expect(catalog).toBe(0);
});

for (const width of [390, 1280]) {
  test(`browse clips and create a source moment at ${width}px`, async ({ page }, info) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width, height: 844 });
    const requests: string[] = [];
    const clips = [
      { ...clip, id: "first", hook_title: "A clear idea", reasoning: "A short tip with an example." },
      { ...clip, id: "second", hook_title: "The follow-up", clip_order: 2, virality_score: 68 },
    ];
    const words = "One quick example. Try this simple change. Then listen again.".split(" ")
      .map((text, i) => ({ start: i, end: i + 0.8, text }));
    let created: { start: number; end: number } | undefined;
    await page.route("**/api/tasks/one", route => route.fulfill({ json: { ...generation, clips } }));
    await page.route("**/api/tasks/one/moments", route => {
      if (route.request().method() === "GET") return route.fulfill({ json: {
        words, transcript: "", duration: 90, available: [[0, 15], [30, 46]], min_seconds: 1, max_seconds: 180,
      } });
      created = route.request().postDataJSON();
      return route.fulfill({ status: 202, json: { id: "new", status: "queued", progress: 0 } });
    });
    await page.route("**/api/tasks/one/moments/new", route =>
      route.fulfill({ json: { id: "new", status: "completed", progress: 100, clip_id: "chosen" } }));
    page.on("request", request => requests.push(request.url()));
    await page.goto("/tasks/one");
    await page.getByRole("button", { name: "Preview A clear idea" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("link", { name: "Edit", exact: true })).toHaveAttribute("href", "/tasks/one/edit?clip=first");
    await expect(dialog.getByRole("button", { name: "Copy clip link" })).toBeInViewport();
    await dialog.getByRole("button", { name: "Next clip" }).click();
    await expect(dialog.getByRole("heading", { name: "The follow-up" })).toBeVisible();
    await expect(dialog.getByRole("img", { name: "Virality score 68/100" })).toBeInViewport();
    await expect(dialog.getByRole("button", { name: "Create another clip" })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Clip actions" }).click();
    await page.getByRole("menuitem", { name: "Create another clip" }).click();
    await expect(dialog.getByRole("heading", { name: "Create another clip" })).toBeVisible();
    await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue(clip.start_time);
    await expect(dialog.getByLabel("End", { exact: true })).toHaveValue(clip.end_time);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("article")).toHaveCount(2);
    expect(requests.some(url => url.endsWith("/review"))).toBe(false);
    await page.getByRole("button", { name: "More actions", exact: true }).click();
    await page.getByRole("menuitem", { name: "Find a moment" }).click();
    // Select forwards by clicking and backwards with one mouse gesture.
    await dialog.locator('[data-word="1"]').click();
    await dialog.locator('[data-word="3"]').click();
    await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue("0:01");
    await expect(dialog.getByLabel("End", { exact: true })).toHaveValue("0:03.8");
    const from = await dialog.locator('[data-word="7"]').boundingBox();
    const to = await dialog.locator('[data-word="2"]').boundingBox();
    await page.mouse.move(from!.x + 5, from!.y + 8);
    await page.mouse.down();
    await page.mouse.move(to!.x + 5, to!.y + 8, { steps: 14 });
    await page.mouse.up();
    await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue("0:02");
    await expect(dialog.getByLabel("End", { exact: true })).toHaveValue("0:07.8");
    await dialog.getByRole("searchbox").fill("simple change");
    await dialog.getByRole("button", { name: /Select match/ }).click();
    await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue("0:05");
    await dialog.getByRole("button", { name: "Add sentence after" }).click();
    await expect(dialog.getByLabel("End", { exact: true })).toHaveValue("0:09.8");
    await dialog.getByLabel("End", { exact: true }).fill("0:36");
    const create = dialog.getByRole("button", { name: "Create clip" });
    await expect(create).toBeDisabled();
    await expect(dialog.getByText(/within one available passage/)).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Use 0:30 – 0:36" })).toBeVisible();
    await dialog.getByRole("button", { name: "Use 0:05 – 0:15" }).click();
    await expect(dialog.getByLabel("Start", { exact: true })).toHaveValue("0:05");
    await expect(dialog.getByLabel("End", { exact: true })).toHaveValue("0:15");
    await expect(create).toBeEnabled();
    expect(created).toBeUndefined();
    await dialog.getByLabel("End", { exact: true }).fill("0:09.8");
    await expect(create).toBeInViewport();
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await page.screenshot({ path: info.outputPath("moment.png") });
    await create.click();
    await expect(page.getByRole("link", { name: "Edit new clip" })).toHaveAttribute("href", "/tasks/one/edit?clip=chosen");
    expect(created).toMatchObject({ start: 5, end: 9.8 });
    expect(requests.filter(url => url.includes("/prepare"))).toEqual([]);
  });
}

for (const width of [390, 1280]) {
  test(`creator presets survive reloading, remember caption position and allow one-off changes at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    let studio = { revision: 0, presets: [], defaultPreset: null };
    let submitted: Record<string, unknown> | undefined;
    await page.route("**/api/tasks/billing-summary", r => r.fulfill({ json: { monetization_enabled: false } }));
    await page.route(/\/api\/tasks\/?(\?.*)?$/, r => r.fulfill({ json: { tasks: [] } }));
    await page.route("**/api/announcements**", r => r.fulfill({ json: { announcements: [] } }));
    await page.route("**/api/preferences", r => r.fulfill({ json: { studioSettings: studio, clipLength: "medium" } }));
    await page.route("**/api/preferences/studio", r => {
      if (r.request().method() === "PATCH") {
        const { revision, change } = r.request().postDataJSON();
        if (revision !== studio.revision) return r.fulfill({ status: 409 });
        studio = { ...studio, ...change, revision: revision + 1 };
      }
      return r.fulfill({ json: studio });
    });
    await page.route("**/api/tasks/create", r => {
      submitted = r.request().postDataJSON();
      return r.fulfill({ json: { task_id: "one" } });
    });
    await page.route("**/api/broll/status", r => r.fulfill({ json: { configured: true } }));
    await page.route("**/api/service-status/video-downloads", r => r.fulfill({ json: { component: { status: "operational" } } }));
    await page.goto("/");
    await page.getByRole("button", { name: /^Clip options:/ }).click();
    await expect(page.getByRole("tab", { name: /B-roll/ })).toHaveCount(0);
    await page.getByRole("radio", { name: /Short/ }).click();
    await page.getByRole("tab", { name: /Captions/ }).click();
    await page.getByRole("button", { name: "Customize", exact: true }).click();
    await page.getByRole("button", { name: "Top", exact: true }).click();
    await page.getByRole("tab", { name: /Presets/ }).click();
    await page.getByLabel("Preset name").fill("Demo");
    await page.getByRole("button", { name: "Save preset" }).click();
    await page.getByRole("button", { name: "Make Demo the default" }).click();
    await expect(page.getByRole("button", { name: "Stop using Demo by default" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.getByRole("dialog").screenshot({ path: info.outputPath(`preset-${width}.png`) });
    await page.reload();
    const chip = page.getByRole("button", { name: /^Clip options:/ });
    await expect(chip).toContainText("Demo");
    await chip.click();
    await page.getByRole("tab", { name: /Captions/ }).click();
    await expect(page.getByRole("button", { name: "Top", exact: true })).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("button", { name: "Middle", exact: true }).click();
    await page.keyboard.press("Escape");
    await expect(chip).not.toContainText("Demo");
    await page.getByPlaceholder("Paste a video link").fill("https://www.youtube.com/watch?v=abcdefghijk");
    await page.getByRole("button", { name: "Generate clips", exact: true }).click();
    await expect.poll(() => submitted).toMatchObject({ caption_position: .5, clip_length: "short" });
    expect(studio.presets).toMatchObject([{ settings: { captionPosition: .23 } }]);
  });
}

test("creator controls are reachable on small screens in every language", async ({ page, context, baseURL }, info) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 320, height: 740 });
  const studio = { revision: 0, presets: [], defaultPreset: null, corrections: [], styles: [] };
  await page.route("**/api/tasks/billing-summary", r => r.fulfill({ json: { monetization_enabled: false } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, r => r.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/announcements**", r => r.fulfill({ json: { announcements: [] } }));
  await page.route("**/api/preferences", r => r.fulfill({ json: { studioSettings: studio } }));
  await page.route("**/api/preferences/studio", r => r.fulfill({ json: studio }));
  await page.route("**/api/broll/status", r => r.fulfill({ json: { configured: true } }));
  await page.route("**/api/service-status/video-downloads", r => r.fulfill({ json: { component: { status: "operational" } } }));
  const clips = [{ ...clip, review_status: "kept" }, { ...clip, id: "second", clip_order: 2, review_status: "skipped" }];
  await page.route("**/api/tasks/one", r => r.fulfill({ json: { ...generation, clips, clips_count: 2 } }));
  await page.route("**/api/tasks/one/moments", r => r.fulfill({ json: {
    words: [{ text: "Demo", start: 0, end: 4 }], transcript: "", duration: 50,
    available: [[0, 30]], min_seconds: 1, max_seconds: 180,
  } }));
  const dialog = page.getByRole("dialog");
  for (const locale of locales) {
    const task = JSON.parse(readFileSync(`messages/${locale}/task.json`, "utf-8"));
    const home = JSON.parse(readFileSync(`messages/${locale}/home.json`, "utf-8"));
    await context.addCookies([{ name: LOCALE_COOKIE, value: locale, url: baseURL! }]);
    await page.goto("/");
    await expect(page.locator('[data-tour="composer-generate"]')).toHaveText(home.generateByWorkflow.highlights, { timeout: 20_000 });
    expect.soft(await page.locator('[data-tour="composer"]').evaluate(el => el.scrollWidth <= el.clientWidth + 1), locale + " composer").toBe(true);
    await page.locator('[data-tour="composer-settings"]').click();
    await page.locator("#composer-settings-tab-presets").click();
    await expect(page.getByLabel(home.presets.name)).toBeInViewport();
    await dialog.getByRole("button", { name: home.presets.more }).click();
    await expect(page.locator("#composer-settings-tab-broll")).toBeInViewport();
    await expect.soft(page.locator("#composer-settings-panel"), locale).toBeInViewport();
    await expect(page.locator("#composer-settings-tab-limits")).toBeInViewport();
    await page.screenshot({ path: info.outputPath(`presets-${locale}.png`) });
    expect.soft(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1), locale + " presets").toBe(true);
    await page.goto("/tasks/one");
    await expect(page.getByRole("button", { name: task.downloadAll, exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath(`review-${locale}.png`), fullPage: true });
    const overflowing = await page.locator("article").evaluateAll(items =>
      items.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.textContent));
    expect.soft(overflowing, locale + " clip actions").toEqual([]);
    const tile = page.locator("article").first();
    await expect(tile.getByRole("link", { name: task.edit, exact: true })).toBeVisible();
    await expect(page.getByRole("tablist")).toHaveCount(0);
    await expect(tile.getByRole("button", { name: task.deleteClip, exact: true })).toHaveCount(0);
    expect.soft(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), locale + " review").toBe(true);
    await tile.getByRole("button", { name: task.preview.replace("{title}", task.clipNumber.replace("{order}", "1")), exact: true }).click();
    await expect(dialog.getByRole("button", { name: task.review.shareClip, exact: true })).toBeInViewport();
    await dialog.getByRole("button", { name: task.next, exact: true }).click();
    await expect(dialog.getByRole("button", { name: task.download, exact: true })).toBeInViewport();
    await expect(dialog.getByRole("button", { name: task.delete, exact: true })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: task.moreActions, exact: true }).click();
    await page.getByRole("menuitem", { name: task.moment.title, exact: true }).click();
    const create = dialog.getByRole("button", { name: task.moment.create, exact: true });
    await expect(create).toBeEnabled();
    await create.scrollIntoViewIfNeeded();
    await expect(create).toBeInViewport();
    await page.screenshot({ path: info.outputPath(`moment-${locale}.png`) });
    expect.soft(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1), locale + " moment").toBe(true);
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: task.moreActions }).click();
    await expect(page.getByRole("menuitem", { name: task.review.shareAll, exact: true })).toBeVisible();
    await page.getByRole("menuitem", { name: task.restyle }).click();
    await expect(dialog.getByRole("heading", { name: task.settingsTitle })).toBeVisible();
    await dialog.screenshot({ path: info.outputPath(`restyle-${locale}.png`) });
    expect.soft(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1), locale + " restyle").toBe(true);
  }
});

test("rebuild keeps caption sizes readable on small screens in every language", async ({ page, context, baseURL }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 320, height: 740 });
  await page.route("**/api/tasks/one", route => route.fulfill({ json: { ...generation, clips: [clip] } }));
  for (const locale of locales) {
    const task = JSON.parse(readFileSync(`messages/${locale}/task.json`, "utf-8"));
    const home = JSON.parse(readFileSync(`messages/${locale}/home.json`, "utf-8"));
    await context.addCookies([{ name: LOCALE_COOKIE, value: locale, url: baseURL! }]);
    await page.goto("/tasks/one");
    await page.getByRole("button", { name: task.moreActions, exact: true }).click();
    await page.getByRole("menuitem", { name: task.rebuildClips }).click();
    const panel = page.getByRole("dialog", { name: task.rebuildClips });
    await expect(panel.getByText(task.rebuildDescription)).toBeVisible();
    const sizes = panel.getByRole("group", { name: home.captionSize.size });
    await expect(sizes.getByRole("button")).toHaveCount(4);
    await page.evaluate(() => document.fonts.ready);
    expect.soft(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1), locale).toBe(true);
    const clipped = await sizes.getByRole("button").evaluateAll(buttons =>
      buttons.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.textContent));
    expect.soft(clipped, locale).toEqual([]);
    const large = sizes.getByRole("button", { name: home.captionSize.large });
    await large.click();
    await expect(large).toHaveAttribute("aria-pressed", "true");
  }
});
