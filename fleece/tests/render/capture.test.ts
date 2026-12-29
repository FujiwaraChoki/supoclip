import assert from "node:assert/strict";
import { execFileSync, spawn, spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { createBrowser, openBrowser, type Browser } from "../../src/capture/browser.ts";
import { captureFrames, captureOverlay, inspectLayers } from "../../src/capture/index.ts";
import { drawOverlay, pageSource, type Film } from "../../src/capture/overlay.ts";
import { ChromeGone } from "../../src/capture/cdp.ts";
import { drawFrames, inspectPage } from "../../src/capture/stills.ts";
import { exampleProject } from "../../src/cli/example.ts";
import { FleeceError } from "../../src/errors.ts";
import { resolveProject } from "../../src/project/index.ts";
import { loadTheme } from "../../src/runtime/index.ts";
import { expandTemplate, loadLibrary, parseTemplate } from "../../src/template/index.ts";
import type { ResolvedLayer, ResolvedVideo } from "../../src/types.ts";
import { film, pageWith, source } from "../fixtures/capture/stub.ts";
import { probe } from "../unit/project/fixture.ts";

const dir = mkdtempSync(join(tmpdir(), "capture-test-"));
// Chrome's private folders of this test land here, so that anything left over is ours.
const scratch = mkdtempSync(join(dir, "tmp-"));
const out = (name: string): string => join(dir, name);

/** One checksum per frame of the film, also for those that repeat the one before. */
function frames(path: string): string[] {
  const text = execFileSync("ffmpeg", ["-v", "error", "-i", path, ...(path.endsWith(".mov") ? ["-vf", "fps=30:start_time=0"] : []), "-pix_fmt", "rgba", "-f", "framemd5", "-"], { encoding: "utf8", maxBuffer: 1e8 });
  return text.split("\n").filter((line) => line && !line.startsWith("#")).map((line) => line.split(",").at(-1)!.trim());
}

/** Processes whose command line mentions `text`, without the ones that look for it. */
function processes(text: string): string[] {
  return spawnSync("ps", ["-ww", "-eo", "pid=,pgid=,args="], { encoding: "utf8" }).stdout.split("\n").filter((line) => line.includes(text) && line.trim() && !line.includes("ps -ww"));
}

let browser: Browser;
let tmpBefore: string | undefined;
before(async () => {
  tmpBefore = process.env.TMPDIR;
  process.env.TMPDIR = scratch;
  browser = await openBrowser({ concurrency: 4 });
});
after(async () => {
  await browser.close();
  assert.deepEqual(readdirSync(scratch), [], "private folders are removed");
  assert.deepEqual(processes(scratch), [], "no Chrome is left");
  process.env.TMPDIR = tmpBefore;
  rmSync(dir, { recursive: true, force: true });
});

test("one process and four give the same pixels, also when a piece starts inside an entrance or an exit", async (t) => {
  // Pieces of 90 frames: layers moved so that borders fall into the slam (frame 90) and into the fade out (frame 180).
  const long: Film = { ...film, frames: 330, layers: [{ id: "price", kind: "scene", start: 0, end: 11 }] };
  const moved = { ...source, html: source.html
    .replace(`data-start="500" data-end="2500"`, `data-start="2700" data-end="6060"`)
    .replace(`data-start="1200" data-end="2200"`, `data-start="0" data-end="11000"`)
    .replace(`data-start="3500" data-end="4500"`, `data-start="2900" data-end="9100"`) };
  const single = await openBrowser({ concurrency: 1 });
  t.after(() => single.close());
  const one = await drawOverlay(long, moved, out("one.mov"), { browser: single });
  const four = await drawOverlay(long, moved, out("four.mov"), { browser });
  assert.equal(one.drawn, four.drawn);
  const [a, b] = [frames(out("one.mov")), frames(out("four.mov"))];
  assert.equal(a.length, 330);
  assert.deepEqual(a, b);
  assert.notEqual(a[90], a[89], "something moves across the first border");
});

test("frames without layers are blank, still frames are stored once, and the count is exact", async () => {
  const result = await drawOverlay(film, source, out("counts.mov"), { browser });
  assert.equal(result.frames, 150);
  assert.equal(result.drawn + result.blank + result.reused, 150);
  assert.ok(result.blank >= 56 && result.blank <= 58, `blank ${result.blank}`);
  assert.ok(result.reused >= 10, `the caption stands still, reused ${result.reused}`);
  assert.deepEqual(result.problems, []);

  const sums = frames(out("counts.mov"));
  assert.equal(sums.length, 150);
  assert.equal(sums[0], sums[149]);
  assert.notEqual(sums[40], sums[0]);

  // The shortcut for still frames must never hide a change: every frame equals the one drawn on its own.
  const alone = await drawFrames(film, source, [115, 125, 131].map((f) => f / 30), out("alone"), { browser });
  const check = [115, 125, 131].map((f, i) => [f, pixels(alone[i]!)] as const);
  for (const [frame, sum] of check) assert.equal(sums[frame], sum, `frame ${frame}`);
});

const pixels = (png: string): string => frames(png)[0]!;

test("what stands still is not photographed again, and what moves then is", async () => {
  const seen = await browser.withPage(source, film, {}, async (page) => {
    const pictures = new Map<number, string>();
    let last = "";
    for (let f = 110; f < 140; f++) pictures.set(f, last = (await page.picture(f / 30)) ?? last);
    const taken = page.photographs;
    const changes = [...pictures.values()].filter((picture, i, all) => picture !== all[i - 1]).length;
    // One more tells that a picture stands still, after each change at most.
    assert.ok(taken <= 2 * changes && taken < 30, `${taken} photographs of ${changes} pictures`);
    for (const [f, picture] of pictures) {
      page.forget();
      assert.equal(await page.picture(f / 30), picture, `frame ${f}`);
    }
    return changes;
  });
  assert.ok(seen > 1 && seen < 20, `${seen} pictures`);
});

test("a video without layers needs no Chrome and is a normal transparent movie", async () => {
  const empty: Film = { ...film, width: 1080, height: 1920, scale: 1, frames: 45, fps: 29.97, layers: [] };
  const result = await drawOverlay(empty, source, out("empty.mov"), {});
  assert.deepEqual([result.drawn, result.blank], [0, 45]);
  const info = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-count_frames", "-show_streams", "-of", "json", out("empty.mov")], { encoding: "utf8" })).streams[0];
  // One picture for 44 frames, and the last frame by itself.
  assert.deepEqual([info.codec_name, info.pix_fmt, info.width, info.height, info.nb_read_frames], ["png", "rgba", 1080, 1920, "2"]);
  assert.ok(Math.abs(Number(info.duration) - 45 / 29.97) < 1e-5);
  assert.equal(new Set(frames(out("empty.mov"))).size, 1);
});

test("every size comes out exactly, with the whole page in it, with and without frame control", async (t) => {
  const plain = await createBrowser({ concurrency: 1 }, false);
  t.after(() => plain.close());
  const marked = pageWith(`<i style="position:absolute;right:0;bottom:0;width:60px;height:60px;background:lime"></i><style>body{position:relative;width:1080px;height:100vh}</style>`);
  for (const [width, height] of [[1080, 1920], [720, 1280], [1080, 1080], [608, 1080], [406, 720], [1440, 2560]] as const) {
    const sized: Film = { ...film, width, height, scale: width / 1080 };
    for (const use of [browser, plain]) {
      const [path] = await drawFrames(sized, marked, [1], out(`size-${width}`), { browser: use });
      const edge = (x: number): number[] => [...execFileSync("ffmpeg", ["-v", "error", "-i", path!, "-vf", `crop=1:1:${x}:${height - 5}`, "-pix_fmt", "rgba", "-f", "rawvideo", "-"])];
      assert.deepEqual(edge(width - 5), [0, 255, 0, 255], `${width}x${height}`);
      assert.deepEqual(edge(width - Math.ceil(70 * sized.scale)), [0, 0, 0, 0], `${width}x${height}`);
    }
  }
});

test("without frame control (macOS) the pictures are right too", async (t) => {
  const plain = await createBrowser({ concurrency: 2 }, false);
  t.after(() => plain.close());
  const at = [0.7, 0.9, 1.4, 1.75, 2, 4];
  const a = await drawFrames(film, source, at, out("plain"), { browser: plain });
  const b = await drawFrames(film, source, at, out("exact"), { browser });
  a.forEach((path, i) => assert.equal(pixels(path), pixels(b[i]!), `${at[i]} s`));
  const movie = await drawOverlay(film, source, out("plain.mov"), { browser: plain });
  assert.equal(movie.frames, 150);
  assert.equal(frames(out("plain.mov"))[125], frames(out("counts.mov"))[125]);
});

test("page scripts do not run, and only listed files are served", async () => {
  let hits = 0;
  const server = createServer((_, response) => { hits++; response.end("x"); }).listen(0, "127.0.0.1");
  await new Promise((resolve) => server.once("listening", resolve));
  const local = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  writeFileSync(out("red.png"), execFileSync("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=0.04", "-f", "image2pipe", "-c:v", "png", "-"]));
  const box = (x: number): string => `style="position:absolute;top:0;left:${x}px;width:100px;height:100px"`;
  const evil = pageWith(`<script>document.body.textContent = ""</script>
    <img src="${local}/pixel.png" onerror="document.body.textContent=''">
    <img src="file:///etc/hostname"><link rel="stylesheet" href="${local}/a.css"><link rel="preconnect" href="${local}">
    <iframe src="${local}/frame"></iframe>
    <img src="/not-listed.png"><img src="/constructor"><img src="/gone.png">
    <img src="/red.png" ${box(0)}>`, { "/red.png": out("red.png"), "/gone.png": out("gone.png") });
  const [path] = await drawFrames(film, evil, [1.5], out("evil"), { browser });
  const movie = await drawOverlay({ ...film, frames: 24 }, evil, out("evil.mov"), { browser });
  server.close();
  assert.equal(hits, 0);
  const pixel = execFileSync("ffmpeg", ["-v", "error", "-i", path!, "-vf", "crop=1:1:20:20", "-pix_fmt", "rgba", "-f", "rawvideo", "-"]);
  assert.ok(pixel[0]! > 250 && pixel[1]! < 5 && pixel[3] === 255, "the listed picture is there");
  const reported = movie.problems.map((p) => `${p.code} ${/"([^"]+)"/.exec(p.message)?.[1] ?? p.where}`);
  for (const expected of [`blocked-request ${local}/pixel.png`, "blocked-request https://fleece.invalid/not-listed.png", "blocked-request https://fleece.invalid/constructor", `missing-asset ${out("gone.png")}`])
    assert.ok(reported.includes(expected), `${expected} in\n${reported.join("\n")}`);
});

test("a font that is listed is used", async () => {
  const font = new URL("../../fonts/Anton-Regular.ttf", import.meta.url).pathname;
  const text = (family: string): string => `<style>@font-face{font-family:Own;src:url(/own.ttf);font-display:block}</style><p style="position:absolute;top:0;margin:0;font:90px ${family};color:#fff">Will it wait</p>`;
  const [withFont] = await drawFrames(film, pageWith(text("Own,serif"), { "/own.ttf": font }), [1], out("font"), { browser });
  const [without] = await drawFrames(film, pageWith(text("serif"), { "/own.ttf": font }), [1], out("nofont"), { browser });
  assert.notEqual(pixels(withFont!), pixels(without!));
});

test("an animated picture shows the same frame whenever it is drawn", async () => {
  execFileSync("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc=s=100x100:r=20:d=2", out("moving.gif")]);
  const gif = pageWith(`<img src="/m.gif" style="position:absolute;top:0;left:0">`, { "/m.gif": out("moving.gif") });
  // Frames 110 to 125: the caption has landed, so only the GIF could still change.
  const result = await drawOverlay(film, gif, out("gif.mov"), { browser });
  assert.equal(new Set(frames(out("gif.mov")).slice(118, 129)).size, 1);
  assert.ok(result.reused >= 10);
});

test("inspection visits every moment and names the layer", async () => {
  const problems = await inspectPage(film, source, [1, 4, 1], { browser });
  assert.deepEqual(problems.map((p) => [p.where, p.scene]), [["scenes.price", "price"], ["captions.words", undefined]]);
});

/** The Chrome whose private folder is in `folder`: its main process and its tabs. */
function chromeIn(folder: string): { main: number; tabs: number[] } {
  const all = processes("").map((line) => /^\s*(\d+)\s+(\d+)\s+(.*)$/.exec(line)!).map(([, pid, group, args]) => ({ pid: Number(pid), group: Number(group), args: args! }));
  const main = all.find(({ args }) => args.includes(`--user-data-dir=${folder}`))!.pid;
  return { main, tabs: all.filter(({ group, args }) => group === main && args.includes("--type=renderer")).map(({ pid }) => pid) };
}

/** Opens a browser whose private folder is in a folder of its own. */
async function openIn(folder: string, options: Parameters<typeof openBrowser>[0]): Promise<Browser> {
  process.env.TMPDIR = mkdtempSync(join(scratch, folder));
  try {
    return await openBrowser(options);
  } finally {
    process.env.TMPDIR = scratch;
  }
}

/** The same browser, calling `disturb` before the picture at 1.5 s. */
const disturbed = (own: Browser, disturb: () => void): Browser => ({
  ...own,
  withPage: (s, stage, options, use) => own.withPage(s, stage, options, (page) => {
    const picture = page.picture.bind(page);
    page.picture = (seconds) => {
      if (Math.abs(seconds - 1.5) < 0.01) disturb();
      return picture(seconds);
    };
    return use(page);
  }),
});

for (const victim of ["browser", "tab"] as const) {
  test(`when the ${victim} dies, its piece is drawn again in a fresh Chrome`, async (t) => {
    const own = await openIn(`dies-${victim}-`, { concurrency: 1 });
    t.after(() => own.close());
    let kills = 0;
    const kill = (): void => {
      if (kills++) return;
      const { main, tabs } = chromeIn(join(scratch, readdirSync(scratch).find((name) => name.startsWith(`dies-${victim}-`))!));
      for (const pid of victim === "tab" ? tabs : [main]) process.kill(pid, "SIGKILL");
    };
    const result = await drawOverlay(film, source, out("killed.mov"), { browser: disturbed(own, kill) });
    await own.close();
    assert.equal(kills, 2, "drawn twice");
    assert.equal(result.frames, 150);
    assert.deepEqual(frames(out("killed.mov")), frames(out("counts.mov")));
    for (const name of readdirSync(scratch)) if (name.startsWith("dies-")) { assert.deepEqual(readdirSync(join(scratch, name)), []); rmSync(join(scratch, name), { recursive: true }); }
  });
}

test("when it dies again, the capture fails with an explanation and leaves no file", async (t) => {
  const own = await openBrowser({ concurrency: 1 });
  t.after(() => own.close());
  const broken = disturbed(own, () => { throw new ChromeGone("Gone."); });
  await assert.rejects(drawOverlay(film, source, out("dead.mov"), { browser: broken }), (error: FleeceError) => error.problems[0]!.code === "chrome-crashed");
  assert.deepEqual(readdirSync(dir).filter((name) => name.startsWith("dead")), []);
});

test("aborting and running out of time stop everything", async () => {
  const controller = new AbortController();
  const stopped = drawOverlay(film, source, out("aborted.mov"), { concurrency: 2, signal: controller.signal, onProgress: () => controller.abort(new Error("enough")) });
  await assert.rejects(stopped, /enough/);
  await assert.rejects(drawOverlay(film, source, out("late.mov"), { concurrency: 1, timeoutMs: 150 }), (error: FleeceError) => error.problems[0]!.code === "capture-timeout");
  const hanging = { ...source, runtime: source.runtime.replace("async ready() {", "async ready() { await new Promise(() => {});") };
  await assert.rejects(drawOverlay(film, hanging, out("hangs.mov"), { browser, timeoutMs: 1500 }), (error: FleeceError) => error.problems[0]!.code === "capture-timeout");
  assert.deepEqual(readdirSync(dir).filter((name) => /^(aborted|late|hangs)/.test(name)), []);
});

test("an error in the page is reported as such", async () => {
  const bad = { ...source, runtime: source.runtime.replace("seek(seconds) {", `seek(seconds) { if (seconds > 1) throw new Error("no such time");`) };
  await assert.rejects(drawOverlay(film, bad, out("bad.mov"), { browser }), (error: FleeceError) => error.problems[0]!.code === "runtime-failed" && /no such time/.test(error.message));
});

test("the real page: captures agree with each other, and inspection finds text that does not fit", async () => {
  const video = realVideo();
  const [one, two] = [await openBrowser({ concurrency: 1 }), browser];
  try {
    const result = await captureOverlay(video, out("real1.mov"), { browser: one });
    await captureOverlay(video, out("real4.mov"), { browser: two });
    assert.equal(result.blank, 29, "15 frames before the first layer and 14 after the last");
    const sums = frames(out("real1.mov"));
    assert.deepEqual(sums, frames(out("real4.mov")));
    // Any frame on its own is the same picture as in the movie: nothing depends on what was drawn before.
    const some = [140, 17, 18, 95, 20, 61, 104, 16];
    const alone = await captureFrames(video, some.map((f) => f / 30), out("real"), { browser: two });
    some.forEach((frame, i) => assert.equal(pixels(alone[i]!), sums[frame], `frame ${frame}`));
    const problems = await inspectLayers(video, { browser: one });
    assert.ok(problems.length > 0 && problems.every((p) => p.where === "scenes.long" && p.scene === "long"), JSON.stringify(problems));
  } finally {
    await one.close();
  }
});

/** Two scenes and a caption, 5 seconds, made with the real template and runtime modules. */
function realVideo(): ResolvedVideo {
  const { template } = parseTemplate(`<template-info name="line" version="1" kind="scene" min="0.2s" max="9s" regions="top" use="A test."></template-info>
    <prop name="text" type="text" max="80" required lands>The text.</prop>
    <example duration="2">{ "props": { "text": "Hello" }, "at": { "text": 0.2 } }</example>
    <style>.big { font-size: 160px; white-space: nowrap }</style>
    <scene><div class="loud accent big" in="slam" at="@text">{{text}}</div><div class="card" in="rise" at="@text +0.2s" loop="float">\u{1F680} soon</div></scene>`);
  const layer = (id: string, start: number, end: number, y: number, text: string): ResolvedLayer => {
    const anchors = { text: 0.1 };
    const { expanded, problems } = expandTemplate(template!, { props: { text }, anchors, duration: end - start, where: id, scene: id });
    assert.ok(expanded, JSON.stringify(problems));
    return { id, kind: "scene", template: template!, start, end, box: { x: 60, y, w: 960, h: 500 }, region: "top", colors: {}, props: { text }, anchors, expanded };
  };
  return {
    width: 720, height: 1280, scale: 720 / 1080, fps: 30, frames: 150, duration: 5, theme: loadTheme("bold"),
    clips: [], media: [], punches: [], words: [], cues: [], audio: { voice: 1, loudness: -14, truePeak: -1 },
    layers: [layer("short", 0.5, 3.6, 200, "$1,250"), layer("long", 3, 4.5, 1100, "far too long to fit in this box")],
  };
}

test("a Chrome that cannot start says why", async () => {
  const fake = join(dir, "fake-headless-shell");
  writeFileSync(fake, `#!/bin/sh\n[ "$1" = --version ] && echo "Chrome 1.2.3" && exit\necho "[1:1:FATAL:zygote.cc] No usable sandbox!" >&2; exit 1\n`, { mode: 0o755 });
  const chosen = process.env.FLEECE_CHROME;
  process.env.FLEECE_CHROME = fake;
  try {
    await assert.rejects(openBrowser(), (error: FleeceError) => {
      const [problem] = error.problems;
      return problem!.code === "chrome-not-starting" && /No usable sandbox/.test(problem!.message) && /FLEECE_NO_SANDBOX=1/.test(problem!.fix);
    });
  } finally {
    if (chosen === undefined) delete process.env.FLEECE_CHROME;
    else process.env.FLEECE_CHROME = chosen;
  }
});

for (const signal of ["SIGINT", "SIGTERM", "SIGKILL"] as const) {
  test(`${signal} leaves no Chrome behind`, async () => {
    const home = mkdtempSync(join(dir, "signal-"));
    const script = `import { openBrowser } from ${JSON.stringify(new URL("../../src/capture/browser.ts", import.meta.url).href)};
      await openBrowser(); console.log("open"); setInterval(() => {}, 1000);`;
    const child = spawn(process.execPath, ["--input-type=module", "-e", script], { env: { ...process.env, TMPDIR: home }, stdio: ["ignore", "pipe", "inherit"] });
    await new Promise((resolve) => child.stdout.once("data", resolve));
    assert.equal(processes(home).length > 0, true);
    const ended = new Promise((resolve) => child.once("exit", (_, by) => resolve(by)));
    child.kill(signal);
    assert.equal(await ended, signal, "the signal keeps its meaning");
    for (let i = 0; processes(home).length && i < 60; i++) await new Promise((resolve) => setTimeout(resolve, 50));
    assert.deepEqual(processes(home), []);
    // Nobody can clean up after SIGKILL, but at least nothing keeps running.
    if (signal !== "SIGKILL") assert.deepEqual(readdirSync(home), []);
  });
}

test("a job that waits can be stopped, and its time limit starts with its Chrome", async (t) => {
  const own = await openBrowser({ concurrency: 1 });
  t.after(() => own.close());
  let release = (): void => {};
  const held = own.withPage(source, film, {}, () => new Promise<void>((resolve) => { release = resolve; }));
  await new Promise((resolve) => setTimeout(resolve, 300));
  const start = performance.now();
  await assert.rejects(drawOverlay(film, source, out("waits.mov"), { browser: own, signal: AbortSignal.timeout(200) }), /timeout/i);
  assert.ok(performance.now() - start < 1000);
  assert.ok(!own.crowded(), "it no longer stands in the line");
  const patient = drawFrames(film, source, [1], out("patient"), { browser: own, timeoutMs: 2500 });
  await new Promise((resolve) => setTimeout(resolve, 2700));
  release();
  await held;
  assert.equal((await patient).length, 1);
});

test("a long job lets a short one in between two pieces", async (t) => {
  const own = await openBrowser({ concurrency: 1 });
  t.after(() => own.close());
  const long: Film = { ...film, frames: 900, layers: [{ id: "price", kind: "scene", start: 0, end: 30 }] };
  const order: string[] = [];
  let begun = (): void => {};
  const started = new Promise<void>((resolve) => { begun = resolve; });
  const overlay = drawOverlay(long, source, out("long.mov"), { browser: own, onProgress: () => begun() }).then(() => order.push("long"));
  await started;
  await drawFrames(film, source, [1], out("between"), { browser: own }).then(() => order.push("short"));
  await overlay;
  assert.deepEqual(order, ["short", "long"]);
});

test("a scene that takes forever to draw is found before the render", async () => {
  const { template, problems: found } = parseTemplate(`<template-info name="bomb" version="1" use="A test."></template-info><example>{ "props": {} }</example>
    <scene><svg width="900" height="900" viewBox="0 0 900 900"><filter id="f">${'<feMorphology operator="dilate" radius="400"/>'.repeat(50)}</filter><rect width="900" height="900" filter="url(#f)"/></svg></scene>`);
  assert.ok(template, JSON.stringify(found));
  const video = realVideo();
  const { expanded } = expandTemplate(template, { props: {}, anchors: {}, duration: 1.5, where: "bomb" });
  video.layers = [video.layers[0]!, { ...video.layers[1]!, id: "bomb", template, expanded: expanded!, anchors: {} }];
  const start = performance.now();
  const problems = await inspectLayers(video, { browser });
  assert.deepEqual(problems.map((p) => [p.code, p.scene]), [["scene-too-slow", "bomb"]]);
  assert.ok(performance.now() - start < 15_000);
});

test("a fault is reported once, at its largest", async () => {
  const grows = { ...source, runtime: source.runtime.replace("inspect(seconds) {", 'inspect(seconds) { return [{ code: "text-cut-off", severity: "error", layer: "price", message: `Runs ${Math.round(seconds * 10)} px out.`, fix: "f" }];') };
  const problems = await inspectPage(film, grows, [1, 2, 1.5], { browser });
  assert.deepEqual(problems.map((p) => p.message), ["Runs 20 px out."]);
});

test("the real runtime skips holds without redundant photographs and stays exact after inspect", async () => {
  const { template, problems } = parseTemplate(`<template-info name="hold" version="1" kind="scene" min="0.2s" max="9s" regions="top" use="A test."></template-info>
    <prop name="text" type="text" max="40" required lands>The text.</prop>
    <example duration="2">{ "props": { "text": "Hello" }, "at": { "text": 0.8 } }</example>
    <style>.k { display: inline-block } .k.on { color: var(--accent); animation: strike 0.16s ease-out } @keyframes strike { from { scale: 1.08 } }</style>
    <scene><div class="loud"><span class="k" on="@text">{{text}}</span></div></scene>`);
  assert.ok(template, JSON.stringify(problems));
  const anchors = { text: 0.8 };
  const { expanded } = expandTemplate(template, { props: { text: "Steady" }, anchors, duration: 2.4, where: "hold", scene: "hold" });
  const video: ResolvedVideo = {
    ...realVideo(),
    frames: 72,
    duration: 2.4,
    layers: [{ id: "hold", kind: "scene", template: template!, start: 0, end: 2.4, box: { x: 60, y: 200, w: 960, h: 400 }, region: "top", colors: {}, props: { text: "Steady" }, anchors, expanded: expanded! }],
  };
  await browser.withPage(pageSource(video), video, {}, async (page) => {
    const pictures: string[] = [];
    let last = "";
    for (let f = 0; f < 66; f++) pictures.push(last = (await page.picture(f / 30)) ?? last);
    const changes = pictures.filter((pic, i) => pic !== pictures[i - 1]).length;
    // Frame 0, then the 0.16 s CSS animation at 0.8 s: no extra photographs during the holds before or after.
    assert.equal(page.photographs, changes, `${page.photographs} photographs for ${changes} distinct frames`);
    assert.ok(changes <= 8, `expected <= 8 distinct frames, got ${changes}`);
    // Interleaving inspect() must invalidate the cached hold so picture() still returns the inspected frame.
    await page.inspect(1.2);
    assert.equal(await page.picture(1.2), pictures[36]);
    for (const f of [0, 12, 24, 26, 29, 36, 60]) {
      page.forget();
      assert.equal(await page.picture(f / 30), pictures[f], `frame ${f}`);
    }
  });
});

test("hold skipping never misses a switch on microsecond-rounded layer boundaries at 30 fps", async () => {
  const { template, problems } = parseTemplate(`<template-info name="switch" version="1" kind="scene" min="0.2s" max="9s" regions="top" use="A test."></template-info>
    <prop name="text" type="text" max="40" required lands>The text.</prop>
    <example duration="2">{ "props": { "text": "Hello" }, "at": { "text": 0.3 } }</example>
    <style>.a.on { color: var(--accent) } .b.on { color: var(--good) }</style>
    <scene><div class="loud"><span class="a" on="@text">{{text}}</span> <span class="b" on="@text +0.7s">win</span></div></scene>`);
  assert.ok(template, JSON.stringify(problems));
  // Layer starts at frame 2 (66.667 ms). Events at +300 ms (frame 11 = 366.667 ms) and +1000 ms (frame 32 = 1066.667 ms)
  // hit IEEE-754 float drift without microsecond rounding on both (time - start) and (start + event).
  const start = 2 / 30;
  const anchors = { text: 0.3 };
  const { expanded } = expandTemplate(template, { props: { text: "Boundary" }, anchors, duration: 2, where: "switch", scene: "switch" });
  const video: ResolvedVideo = {
    ...realVideo(),
    frames: 60,
    duration: 2,
    layers: [{ id: "switch", kind: "scene", template, start, end: start + 2, box: { x: 60, y: 200, w: 960, h: 400 }, region: "top", colors: {}, props: { text: "Boundary" }, anchors, expanded: expanded! }],
  };
  await browser.withPage(pageSource(video), video, {}, async (page) => {
    const pictures = new Map<number, string>();
    let last = "";
    for (let f = 2; f <= 35; f++) pictures.set(f, last = (await page.picture(f / 30)) ?? last);
    assert.notEqual(pictures.get(11), pictures.get(10), "frame 11 switches at 66.667 + 300 ms");
    assert.notEqual(pictures.get(32), pictures.get(31), "frame 32 switches at 66.667 + 1000 ms");
    assert.equal(page.photographs, 3, "only frames 2, 11 and 32 are photographed");
    for (const f of [2, 10, 11, 31, 32, 35]) {
      page.forget();
      assert.equal(await page.picture(f / 30), pictures.get(f), `frame ${f}`);
    }
  });
});

test("every shipped template matches fresh-clear renders at fractional scale", async () => {
  const footage = out("footage.mp4"), picture = out("picture.png");
  execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", "color=0x5a6470:s=360x640:r=30:d=5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", footage]);
  execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=450x550", "-frames:v", "1", picture]);
  const { library } = loadLibrary();
  for (const template of library.all()) {
    const project = await exampleProject(template, { region: template.regions[0]!, dir, theme: "bold" });
    const { video } = resolveProject({ ...project, size: { width: 720, height: 1280 }, fps: 30 }, { library, probes: { [footage]: probe(5, 360, 640) } });
    assert.ok(video, template.id);
    const src = pageSource(video);
    const fresh = {
      ...src,
      runtime: `${src.runtime}\n;const _step = __fleece.step; __fleece.step = (t) => { document.body.style.contentVisibility = "hidden"; void document.body.offsetHeight; document.body.style.contentVisibility = ""; return _step(t); };`,
    };
    const total = Math.min(video.frames, 60);
    const check = [...new Set([0, 2, 6, 12, 20, 32, 48, total - 1, video.frames - 1].filter((f) => f >= 0 && f < video.frames))];
    const seq = new Map<number, string>();
    await browser.withPage(src, video, {}, async (page) => {
      let last = "";
      for (let f = 0; f < total; f++) {
        const pic = await page.picture(f / 30);
        if (pic !== undefined) last = pic;
        if (check.includes(f)) seq.set(f, last);
      }
      if (total < video.frames) {
        const pic = await page.picture((video.frames - 1) / 30);
        if (pic !== undefined) last = pic;
        seq.set(video.frames - 1, last);
      }
    });
    await browser.withPage(fresh, video, {}, async (page) => {
      for (const f of check) {
        page.forget();
        assert.equal(await page.picture(f / 30), seq.get(f), `${template.id} frame ${f}`);
      }
    });
  }
});
