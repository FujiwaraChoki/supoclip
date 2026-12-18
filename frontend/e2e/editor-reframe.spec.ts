import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { draft } from "../src/lib/editor/document.test-fixture";
import type { EditDocument } from "../src/lib/editor/document";

/**
 * A generated clip as the studio opens it: a landscape source (clean.mp4) and the 9:16 layout it was
 * generated with (layout.mp4), framed on "Generated layout". Covers the three places people got stuck:
 * reframing, moving a cut past the clip's footage, and telling a saved draft from an updated clip.
 */
const generation = { id: "one", user_id: "user", source_title: "A conversation worth sharing", status: "completed", source_type: "upload", clips_count: 1 };
const clip = { id: "clip1", filename: "clip1.mp4", clip_order: 1, duration: 3, text: "Hello world today", video_url: "/tasks/one/clips/clip1/file" };
const generated: EditDocument = { ...draft, framing: { ...draft.framing, fit: "auto" } };
const media = { clean: path.resolve("test-results/reframe-clean.mp4"), layout: path.resolve("test-results/reframe-layout.mp4") };

test.beforeAll(() => {
  mkdirSync(path.dirname(media.clean), { recursive: true });
  const encode = (size: string, file: string) =>
    execFileSync("ffmpeg", [
      "-v", "error", "-y", "-f", "lavfi", "-i", `testsrc2=size=${size}:rate=24:duration=3`,
      "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
      "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", file,
    ]);
  encode("640x360", media.clean);
  encode("360x640", media.layout);
});

async function openStudio(page: Page, draftDocument: EditDocument = generated, firstWordLabel = "Word 1") {
  const saved = { revision: 0, document: structuredClone(draftDocument) };
  const exports: Record<string, unknown>[] = [];
  let basis = "clip1.mp4";
  await page.route("**/api/auth/get-session**", (r) =>
    r.fulfill({ json: {
      session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" },
      user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true },
    } }));
  await page.route("**/api/tasks/one", (r) => r.fulfill({ json: generation }));
  await page.route("**/api/tasks/one/clips", (r) => r.fulfill({ json: { clips: [{ ...clip, filename: basis }] } }));
  await page.route("**/api/fonts/*", (r) =>
    r.fulfill({
      body: readFileSync(path.resolve("../backend/fonts", path.basename(new URL(r.request().url()).pathname) + ".ttf")),
      contentType: "font/ttf",
    }));
  await page.route(/\/api\/tasks\/one\/clips\/clip1\/editor$/, async (r) => {
    if (r.request().method() === "PATCH") {
      const body = r.request().postDataJSON();
      if (body.revision !== saved.revision) return r.fulfill({ status: 409, json: { detail: "A newer draft exists" } });
      saved.revision += 1;
      saved.document = body.document;
      return r.fulfill({ json: { revision: saved.revision } });
    }
    return r.fulfill({ json: {
      status: "ready", basis, duration: 3, width: 640, height: 360, fps: 24, hasAudio: true, hasLayout: true,
      waveform: Array.from({ length: 160 }, (_, i) => 0.2 + Math.abs(Math.sin(i)) * 0.6),
      draft: saved, original: generated, jobs: [],
    } });
  });
  await page.route(/\/api\/tasks\/one\/clips\/clip1\/editor\/exports$/, (r) => {
    exports.push(r.request().postDataJSON());
    return r.fulfill({ status: 202, json: { id: "job1" } });
  });
  await page.route(/\/api\/tasks\/one\/clips\/clip1\/editor\/exports\/job1$/, (r) => {
    basis = "clip1-edited.mp4";
    return r.fulfill({ json: { id: "job1", status: "completed", progress: 100, applied: true, filename: basis, applied_revision: saved.revision } });
  });
  await page.route(/\/editor\/media\/(clean|layout)\.mp4/, (r) => {
    const bytes = readFileSync(r.request().url().includes("layout.mp4") ? media.layout : media.clean);
    const range = r.request().headers()["range"]?.match(/bytes=(\d+)-(\d*)/);
    const start = range ? Number(range[1]) : 0, end = range && range[2] ? Number(range[2]) : bytes.length - 1;
    return r.fulfill({
      status: range ? 206 : 200, body: bytes.subarray(start, end + 1), contentType: "video/mp4",
      headers: { "Accept-Ranges": "bytes", "Content-Length": String(end - start + 1), ...(range ? { "Content-Range": `bytes ${start}-${end}/${bytes.length}` } : {}) },
    });
  });
  await page.route("**/editor/media/thumbnails.jpg**", (r) => r.fulfill({ status: 404 }));
  await page.goto("/tasks/one/edit?clip=clip1");
  await expect(page.getByLabel(firstWordLabel, { exact: true })).toBeVisible();
  await expect.poll(() => page.locator("video").evaluate((v) => (v as HTMLVideoElement).readyState)).toBeGreaterThanOrEqual(2);
  return { saved, exports };
}

async function dragPreview(page: Page, dx: number) {
  const box = (await page.getByLabel("Edited video preview").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + dx, box.y + box.height / 2, { steps: 6 });
  await page.mouse.up();
}

/** The dialog's copy and every action stay inside its box (three long labels once ran out of it). */
async function expectInsideDialog(page: Page) {
  const overflow = await page.getByRole("dialog").evaluate((dialog) => {
    const box = dialog.getBoundingClientRect();
    return [...dialog.querySelectorAll("button, p, h2")]
      .map((element) => ({ text: element.textContent?.trim().slice(0, 40), rect: element.getBoundingClientRect() }))
      .filter(({ rect }) => rect.width > 0 && (rect.left < box.left - 0.5 || rect.right > box.right + 0.5))
      .map(({ text }) => text);
  });
  expect(overflow).toEqual([]);
  expect(await page.getByRole("dialog").evaluate((dialog) => dialog.scrollWidth <= dialog.clientWidth)).toBe(true);
}

test("a generated clip can be reframed by hand, and says so when a drag can't move it", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await openStudio(page);
  await page.getByRole("tab", { name: "Framing" }).click();
  const horizontal = page.getByRole("slider", { name: "Horizontal position", exact: true });

  // The generated layout: no promise that dragging reframes, the inert sliders are off, the way out is offered.
  await expect(page.getByText("Generated layout · choose “Reframe by hand” to move the video")).toBeVisible();
  await expect(page.getByTestId("reframe-notice")).toBeVisible();
  await expect(horizontal).toHaveAttribute("data-disabled", "");
  await expect(page.locator("video").first()).toHaveAttribute("src", /layout\.mp4/);

  // Dragging it changes nothing and explains itself; the explanation carries the fix.
  await dragPreview(page, -80);
  await expect(page.getByText("The generated layout can't be dragged. Reframe by hand to move the video.")).toBeVisible();
  await expect(horizontal).toHaveAttribute("aria-valuenow", "50");
  await expect(page.locator("header").getByRole("status")).toHaveText("All changes saved");
  await page.locator("[data-sonner-toast]").getByRole("button", { name: "Reframe by hand" }).click();

  // The whole source is back, filling the frame, and the same drag now moves it.
  await expect(page.getByRole("radio", { name: "Fill frame" })).toHaveAttribute("data-state", "on");
  await expect(page.getByTestId("reframe-notice")).toBeHidden();
  await expect(page.locator("video").first()).toHaveAttribute("src", /clean\.mp4/);
  await expect.poll(() => page.locator("video").first().evaluate((v) => (v as HTMLVideoElement).videoWidth)).toBe(640);
  await expect(horizontal).not.toHaveAttribute("data-disabled", "");
  await expect(page.getByRole("slider", { name: "Vertical position", exact: true })).toHaveAttribute("data-disabled", "");
  await dragPreview(page, -80);
  await expect.poll(async () => Number(await horizontal.getAttribute("aria-valuenow"))).toBeGreaterThan(55);

  // One step back to the drag-free centred frame, another to the generated layout.
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(horizontal).toHaveAttribute("aria-valuenow", "50");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("radio", { name: "Generated layout" })).toHaveAttribute("data-state", "on");
  await expect(page.getByTestId("reframe-notice")).toBeVisible();
  expect(errors).toEqual([]);
});

test("a cut asked to go past the clip's footage says why it stays", async ({ page }) => {
  await openStudio(page);
  const out = page.getByLabel("Out point seconds", { exact: true });
  await out.fill("6");
  await out.blur();
  await expect(page.getByText("The clip's video ends here, so the cut can't go later. Cuts can shorten a clip, not extend it.")).toBeVisible();
  await expect(out).toHaveValue("3");
  // A cut inside the footage is just a cut.
  await out.fill("2.5");
  await out.blur();
  await expect(out).toHaveValue("2.5");
  await expect(page.locator("header").getByRole("status")).toContainText("All changes saved · not in your clip yet");
});

test("leaving with edits the clip doesn't have yet offers to save the clip first", async ({ page }) => {
  const { exports } = await openStudio(page);
  const status = page.locator("header").getByRole("status");
  await expect(status).toHaveText("All changes saved");
  const out = page.getByLabel("Out point seconds", { exact: true });
  await out.fill("2");
  await out.blur();
  // The draft autosaves, but the clip on the results page is still the old render: the header says so.
  await expect(status).toContainText("All changes saved · not in your clip yet");
  await expect(page.getByRole("button", { name: "Save clip", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Back to generation" }).click();
  const dialog = page.getByRole("dialog", { name: "Your clip doesn't have these edits yet" });
  await expect(dialog).toBeVisible();
  await expectInsideDialog(page);
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(dialog).toBeHidden();
  expect(page.url()).toContain("/tasks/one/edit");

  await page.getByRole("button", { name: "Back to generation" }).click();
  await dialog.getByRole("button", { name: "Save clip and leave" }).click();
  await page.waitForURL(/\/tasks\/one$/);
  expect(exports).toHaveLength(1);
  expect(exports[0]).toMatchObject({ apply_to_clip: true, basis: "clip1.mp4" });
  expect((exports[0].document as EditDocument).segments).toEqual([{ id: "s", start: 0, end: 2 }]);
});

test("leaving with a saved clip, or keeping the draft, goes straight back", async ({ page }) => {
  await openStudio(page);
  // Nothing to apply: no question asked.
  await page.getByRole("button", { name: "Back to generation" }).click();
  await page.waitForURL(/\/tasks\/one$/);

  await page.goto("/tasks/one/edit?clip=clip1");
  const out = page.getByLabel("Out point seconds", { exact: true });
  await expect(out).toBeVisible();
  await out.fill("2");
  await out.blur();
  await expect(page.locator("header").getByRole("status")).toContainText("All changes saved · not in your clip yet");
  await page.getByRole("button", { name: "Back to generation" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Leave, keep draft" }).click();
  await page.waitForURL(/\/tasks\/one$/);
});

test("an earlier draft that was left as a draft is not asked about again", async ({ page }) => {
  // Cut last week and never saved to the clip: the header still says so, but looking is not editing.
  await openStudio(page, { ...generated, segments: [{ id: "s", start: 0, end: 2 }] });
  await expect(page.locator("header").getByRole("status")).toContainText("All changes saved · not in your clip yet");
  await expect(page.getByRole("button", { name: "Save clip", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Back to generation" }).click();
  await page.waitForURL(/\/tasks\/one$/);
});

test("the leave dialog fits its box on a phone and in a language with longer labels", async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "NEXT_LOCALE", value: "de", url: baseURL! }]);
  await page.setViewportSize({ width: 360, height: 740 });
  await openStudio(page, generated, "Wort 1");
  const out = page.getByLabel("Out-Punkt in Sekunden", { exact: true });
  await out.fill("2");
  await out.blur();
  await expect(page.locator("header").getByRole("status")).toContainText("noch nicht in deinem Clip");
  await page.getByRole("button", { name: "Zurück zur Generierung" }).click();
  await expect(page.getByRole("dialog").getByRole("button", { name: "Clip speichern und verlassen" })).toBeVisible();
  await expectInsideDialog(page);
});
