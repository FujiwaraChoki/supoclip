import { expect, test, type Page } from "@playwright/test";

/** Learn from your clips: from the presets menu to clips, results, and presets back in the menu. The API is mocked. */

const look = {
  captions: { font: "Anton", case: "upper", size: 84, color: "#FFFFFF", highlight: "spoken", highlight_style: "color", highlight_color: "#22E36A", outline: 6, outline_color: "#000000", background: null, background_opacity: 0.8, shadow: true, position: 0.72, max_words: 3 },
  title: { show: true, style: "card", font: "Archivo Black", case: "as_spoken", size: 64, color: "#111111", background: "#FFFFFF", accent: null, position: 0.16, stay: true }, pace: "fast", notes: "",
};
const settings = { output_format: "vertical", clip_length: "medium", edit_style: { intensity: "bold", look } };
const clip = (id: string, filename: string, added_by = "person") => ({
  id, filename, added_by, duration_seconds: 30, width: 1080, height: 1920, has_poster: false, has_video: false,
  status: "added", note: null, mood: null, group: null, style_id: null as string | null,
});
const adding = () => ({ id: "run", status: "adding", agent_notes: "", agent_done: false, error_code: null, started_at: null, finished_at: null, clips: [] as ReturnType<typeof clip>[], styles: [] as object[] });

async function mockApp(page: Page, enabled = true) {
  const state = { run: null as ReturnType<typeof adding> | null, presets: [] as object[], events: [] as string[] };
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/feature-tours", (route) => route.fulfill({ json: { ok: true, createdAt: "2099-01-01T00:00:00Z", seen: ["welcome", "fleece", "learn-from-clips"] } }));
  await page.route("**/api/presets", (route) => route.fulfill({ json: { presets: state.presets } }));
  await page.route("**/api/style-learning", (route) => route.fulfill({ json: { enabled, run: state.run, after: "0-0" } }));
  await page.route("**/api/style-learning/**", async (route) => {
    const request = route.request();
    const [, path] = new URL(request.url()).pathname.split("/api/style-learning");
    if (path.endsWith("/events")) {
      await new Promise((done) => setTimeout(done, 200));
      return route.fulfill({ headers: { "content-type": "text/event-stream" }, body: `retry: 200\n\n${state.events.splice(0).join("")}` }).catch(() => {});
    }
    if (path === "/runs") { state.run = adding(); return route.fulfill({ status: 201, json: { run: state.run, after: "0-0" } }); }
    if (path.endsWith("/clips")) {
      const made = clip(`c${state.run!.clips.length}`, `clip-${state.run!.clips.length + 1}.mp4`);
      state.run!.clips.push(made);
      return route.fulfill({ status: 201, json: { clip: made } });
    }
    if (path.endsWith("/styles/s1")) {
      state.run!.styles = [{ ...state.run!.styles[0], ...request.postDataJSON() }];
      return route.fulfill({ json: { style: state.run!.styles[0] } });
    }
    if (path.endsWith("/save")) {
      state.presets = [{ id: "p1", name: (state.run!.styles[0] as { name: string }).name, settings, logo: null }];
      state.run = null;
      return route.fulfill({ json: { presets: state.presets } });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  return state;
}
const video = (name: string) => ({ name, mimeType: "video/mp4", buffer: Buffer.from("not really a video") });

test("goes from the presets menu to clips, and from the results to a new preset", async ({ page }) => {
  const state = await mockApp(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Presets" }).click();
  await page.getByRole("link", { name: /Learn from your clips/ }).click();
  await expect(page).toHaveURL(/\/learn$/);

  const start = page.getByRole("button", { name: "Start learning" });
  await expect(start).toBeDisabled();
  await page.getByTestId("clip-files").setInputFiles([video("a.mp4"), video("b.mp4"), { name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("x") }]);
  await expect(page.getByText("notes.txt isn't a video.")).toBeVisible();
  await expect(page.getByText("Add one more clip to start.")).toBeVisible();
  // The agent's clip arrives by itself.
  const fromAgent = clip("agent", "from-agent.mp4", "agent");
  state.run!.clips.push(fromAgent);
  state.events.push(`id: 1-0\nevent: clip\ndata: ${JSON.stringify({ clip: fromAgent })}\n\n`);
  await expect(page.getByText("from-agent.mp4")).toBeVisible();
  await expect(start).toBeEnabled();

  state.run = {
    ...state.run!, status: "ready", clips: state.run!.clips.map((item) => ({ ...item, style_id: "s1" })),
    styles: [{ id: "s1", position: 0, name: "Style 1", settings, limits: [], kept: true, preset_id: null }],
  };
  await page.reload();
  await expect(page.getByRole("heading", { name: "We found one style" })).toBeVisible();
  await page.getByRole("textbox", { name: "Preset name" }).fill("Studio talk");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Save one preset" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("button", { name: "Edit Studio talk" })).toBeVisible();
});

test("isn't there for anybody else", async ({ page }) => {
  await mockApp(page, false);
  await page.goto("/learn");
  await expect(page).toHaveURL(/\/$/);
  await page.getByRole("button", { name: "Presets" }).click();
  await expect(page.getByRole("button", { name: "Save settings as a preset" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Learn from your clips/ })).toHaveCount(0);
});

test("gives agents their guide", async ({ request }) => {
  const guide = await request.get("/learn.md");
  expect(guide.headers()["content-type"]).toContain("text/markdown");
  expect(await guide.text()).toMatch(/curl[\s\S]+\/learn\/clips[\s\S]+file=@/);
});
