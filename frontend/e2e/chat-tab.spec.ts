import { expect, test, type Page } from "@playwright/test";

/** The agent is the Chat tab: who sees it, and how people who had it as their home screen find it. */

const billing = {
  monetization_enabled: true, plan: "scale", subscription_status: "active", subscription_provider: "stripe",
  usage_count: 4, usage_limit: null, remaining: null, usage_minutes: 320, minute_limit: 1500, remaining_minutes: 1180,
  output_short_side: 1080, legacy_hd: false, billing_interval: "month", can_create_task: true, can_schedule_posts: true,
  upgrade_required: false, reason: null, period_end: "2027-01-10T00:00:00Z", max_youtube_duration_seconds: 10800,
};
const agent = { available: true, reason: null, access: "full", trial: null, plan: "scale", model: "demo", daily_limit: 150, has_chats: true, chat_opened: false, chat_move: "new" as string | null };
const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
const chats = [
  { id: "chat-1", title: "Three clips from the podcast for this week", created_at: hoursAgo(30), updated_at: hoursAgo(3), status: "completed" },
  { id: "chat-2", title: "Tighten clip 2 and post it tomorrow", created_at: hoursAgo(80), updated_at: hoursAgo(50), status: "completed" },
  { id: "chat-3", title: "How are my clips doing?", created_at: hoursAgo(200), updated_at: hoursAgo(190), status: "completed" },
];

async function mockApp(page: Page, status: Partial<typeof agent> | null = {}) {
  const state = { agent: status === null ? null : { ...agent, ...status }, events: [] as { id: string; event: string }[] };
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/tasks/billing-summary", (route) => route.fulfill({ json: billing }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/caption-templates", (route) => route.fulfill({ json: { templates: [{ id: "default", name: "Default", description: "Word captions" }] } }));
  await page.route("**/api/preferences", (route) => route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, (route) => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/social/providers", (route) => route.fulfill({ json: { enabled: true, providers: [] } }));
  await page.route("**/api/social/posts**", (route) => route.fulfill({ json: { posts: [] } }));
  await page.route("**/api/feature-flags", (route) => route.fulfill({ json: { platform: "web", flags: {} } }));
  await page.route("**/api/agent/status", (route) => route.fulfill(state.agent ? { json: state.agent } : { status: 401, json: {} }));
  await page.route("**/api/agent/conversations**", (route) => route.fulfill({ json: { conversations: state.agent?.has_chats ? chats : [] } }));
  await page.route("**/api/agent/memories", (route) => route.fulfill({ json: { memories: [{ id: "m1", note: "Posts on Tuesdays and Thursdays at 7pm" }] } }));
  await page.route("**/api/feature-tours", (route) => {
    if (route.request().method() === "POST") state.events.push(route.request().postDataJSON());
    // Old enough that every feature tour could be due.
    return route.fulfill({ json: { ok: true, createdAt: "2026-01-01T00:00:00Z", seen: ["workflows", "dynamic-edits", "live-clipping", "composer-settings"] } });
  });
  return state;
}

const sidebar = (page: Page) => page.getByRole("navigation", { name: "Main navigation" });

test("shows where the agent went, then a quiet pointer until Chat is opened", async ({ page }) => {
  const state = await mockApp(page);
  await page.goto("/");
  await expect(page.getByTestId("chat-moved-agent")).toBeVisible();
  const card = page.getByTestId("chat-moved");
  await expect(card).toContainText("Your agent moved to Chat");
  await expect(card.getByRole("link", { name: /Three clips from the podcast/ })).toBeVisible();
  // The card sits beside Chat, inside the window.
  const link = (await sidebar(page).getByRole("link", { name: "Chat" }).boundingBox())!;
  const box = (await card.boundingBox())!;
  expect(box.x).toBeGreaterThan(link.x + link.width);
  expect(Math.abs(box.y - link.y)).toBeLessThan(40);

  await card.getByRole("button", { name: "Got it" }).click();
  await expect(card).toBeHidden();
  expect(state.events.map(({ id, event }) => `${id} ${event}`)).toEqual(["chat-moved shown", "chat-moved dismissed"]);

  const pointer = page.getByRole("link", { name: /Looking for your agent/ });
  await expect(pointer).toBeVisible();
  await pointer.click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.getByRole("heading", { name: "Recent chats" })).toBeVisible();
  await expect(sidebar(page).getByRole("link", { name: "Chat" })).toHaveAttribute("aria-current", "page");
  await expect.poll(() => state.events.some((entry) => entry.id === "chat-opened")).toBe(true);

  await sidebar(page).getByRole("link", { name: "Create" }).click();
  await expect(page.locator('[data-tour="composer"]')).toBeVisible();
  await expect(pointer).toHaveCount(0);
  await expect(card).toHaveCount(0);
});

test("on a phone the notice points at Chat in the header", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApp(page);
  await page.goto("/");
  const card = page.getByTestId("chat-moved");
  await expect(card).toBeVisible();
  const box = (await card.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await card.getByRole("link", { name: "Open Chat" }).click();
  await expect(page).toHaveURL(/\/agent$/);
});

test("steps aside as soon as they start on a clip", async ({ page }) => {
  await mockApp(page);
  await page.goto("/");
  await expect(page.getByTestId("chat-moved")).toBeVisible();
  await page.locator('[data-tour="composer-source"] input').first().fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await expect(page.getByTestId("chat-moved")).toBeHidden();
});

test("new and free accounts get a plain create screen", async ({ page }) => {
  await mockApp(page, { available: false, reason: "plan" as never, access: null as never, has_chats: false, chat_move: null });
  await page.goto("/");
  await expect(page.locator('[data-tour="composer"]')).toBeVisible();
  await expect(sidebar(page).getByRole("link", { name: "Agents & API" })).toBeVisible();
  await expect(sidebar(page).getByRole("link", { name: "Chat", exact: true })).toHaveCount(0);
  await expect(page.getByText(/ask the agent/i)).toHaveCount(0);
});

test("chats stay readable after the plan ends, and old links still find them", async ({ page }) => {
  await mockApp(page, { available: false, reason: "plan" as never, access: null as never, chat_opened: true, chat_move: null });
  await page.goto("/?mode=agent");
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.getByRole("link", { name: /How are my clips doing/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Get Creator" })).toBeVisible();
  await expect(page.locator('[data-tour="agent-suggestions"]')).toHaveCount(0);
});

test("someone new to the agent meets it in Chat", async ({ page }) => {
  await mockApp(page, { has_chats: false, chat_move: null });
  await page.goto("/agent");
  const intro = page.getByRole("dialog");
  await expect(intro).toContainText("Meet your agent");
  await intro.getByRole("button", { name: /Show me/ }).click();
  await expect(page.getByText("Say it like you'd say it to an editor")).toBeVisible();
});
