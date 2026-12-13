import { expect, test, type Page } from "@playwright/test";

async function workspace(page: Page) {
  const user = { id: "demo", email: "demo@example.com", emailVerified: true, name: "Demo" };
  const task = { id: "sample", user_id: user.id, source_title: "Field notes from the coast", source_type: "youtube", status: "completed", clips_count: 3, created_at: "2026-12-12T10:00:00Z" };
  const clips = ["The light before sunrise", "A change in the tide", "Behind the lens"].map((hook_title, index) => ({
    id: "clip-" + index, hook_title, clip_order: index + 1, filename: "sample.mp4", duration: 30, text: hook_title, video_url: "/tasks/sample/clips/clip-" + index + "/file",
  }));
  const home = { variant: "tools", latest: { id: task.id, title: task.source_title, clips: 3 }, preferred: task.id, top: { task_id: task.id, title: clips[0].hook_title, views: 3650, total: 7210, hook_type: "question" }, can_mail: true, uploads: [], prefs: null };
  const endpoints: Record<string, unknown> = {
    "auth/get-session": { session: { id: "demo", userId: user.id, expiresAt: "2099-01-01T00:00:00Z" }, user },
    "creator/home": home, "creator/style/sample": { clip_length: "short", output_format: "vertical_fit" },
    "tasks/sample": task, "tasks/sample/clips": { clips }, "tasks": { tasks: [task] },
    "tasks/billing-summary": { monetization_enabled: false, can_schedule_posts: true },
    "social/connections": { connections: [{ id: "demo-channel", provider: "youtube", display_name: "Demo channel", status: "active" }] },
    "social/providers": { enabled: true, can_schedule: true, providers: [{ provider: "youtube", configured: true, supported_privacy_levels: ["public","private"] }] },
    "social/posts": { posts: [] }, "fonts": { fonts: [] }, "tasks/workflows": { enabled: false, workflows: [] },
    "announcements": { announcements: [] }, "caption-templates": { templates: [{ id: "default", name: "Default" }] },
    "service-status/video-downloads": { component: { status: "operational" } },
  };
  await page.route("**/api/**", route => {
    const key = new URL(route.request().url()).pathname.slice(5).replace(/\/$/, "");
    return route.fulfill({ json: endpoints[key] ?? {} });
  });
}

test("continues a project, offers review before automation, and reuses the look", async ({ page }) => {
  await workspace(page);
  let watch: Record<string, unknown> | undefined;
  await page.route("**/api/creator/channel", route => {
    watch = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/?mode=manual");
  await expect(page.getByText("7,210 total views")).toBeVisible();
  await page.getByRole("button", { name: "Follow a channel" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Clip new uploads automatically")).not.toBeChecked();
  await dialog.getByPlaceholder("youtube.com/@…").fill("@example");
  await dialog.getByRole("button", { name: "Follow a channel" }).click();
  await expect.poll(() => watch).toMatchObject({ automatic: false, style: "sample", clips: 3, budget: 60 });
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: "Use favorite style" }).click();
  await expect(page.getByRole("button", { name: /^Settings:/ })).toContainText(/15.*30/);
});

test("plans one reviewed clip per day on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await workspace(page);
  const posts: Record<string, unknown>[] = [];
  await page.route("**/api/social/posts**", route => {
    if (route.request().method() === "GET") return route.fulfill({ json: { posts: [] } });
    posts.push(route.request().postDataJSON());
    return route.fulfill({ json: { post: { id: "scheduled-" + posts.length, status: "scheduled" } } });
  });
  await page.goto("/tasks/sample");
  await page.getByRole("button", { name: "Plan daily posts" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Schedule 3 posts" })).toBeDisabled();
  await dialog.getByLabel("Choose visibility").selectOption("private");
  await dialog.getByRole("checkbox").nth(1).uncheck();
  await dialog.locator("input[type=datetime-local]").fill("2030-05-12T12:30");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await dialog.getByRole("button", { name: "Schedule 2 posts" }).click();
  await expect(dialog).toBeHidden();
  expect(posts.map(p => p.clip_id)).toEqual(["clip-0", "clip-2"]);
  expect(posts.every(p => p.schedule_only && p.privacy_level === "private")).toBeTruthy();
  expect(Date.parse(String(posts[1].scheduled_for)) - Date.parse(String(posts[0].scheduled_for))).toBe(86400000);
});

test("a retry keeps the next date and skips confirmed posts", async ({ page }) => {
  await workspace(page);
  const attempts: { clip_id: string; scheduled_for: string }[] = [];
  await page.route("**/api/social/posts**", route => {
    if (route.request().method() === "GET") return route.fulfill({ json: { posts: [] } });
    attempts.push(route.request().postDataJSON());
    if (attempts.length === 2) return route.fulfill({ status: 422, json: {} });
    return route.fulfill({ json: { post: { id: "scheduled-" + attempts.length, status: "scheduled" } } });
  });
  await page.goto("/tasks/sample");
  await page.getByRole("button", { name: "Plan daily posts" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Choose visibility").selectOption("private");
  await dialog.getByRole("button", { name: "Schedule 3 posts" }).click();
  await dialog.getByRole("button", { name: "Schedule 2 posts" }).click();
  await expect(dialog).toBeHidden();
  expect(attempts.map(p => p.clip_id)).toEqual(["clip-0", "clip-1", "clip-1", "clip-2"]);
  expect(attempts[2].scheduled_for).toEqual(attempts[1].scheduled_for);
});
