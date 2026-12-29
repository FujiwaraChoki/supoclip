import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { drawFrames } from "../../src/engine/pictures.ts";
import { footageFrame, planningFrames } from "../../src/media/render.ts";
import type { ResolvedVideo } from "../../src/types.ts";
import { counter, ffmpeg, makeClip, makeVideo, scratchDir } from "./media-helpers.ts";

async function singleSeeks(video: ResolvedVideo, samples: number[], dir: string, overlays?: Map<number, string>): Promise<string[]> {
  const path = (n: number) => `${dir}/frame-${String(n).padStart(6, "0")}.jpg`;
  for (const n of new Set(samples)) {
    await footageFrame(video, n / video.fps, path(n), { overlay: overlays?.get(n) });
  }
  return samples.map(path);
}

test("one planning pass gives the same JPEGs as separate seeks, including frames held between cuts", async (t) => {
  const dir = scratchDir("planning");
  t.after(dir.remove);
  const path = dir.path("source.mp4");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=640x360:r=60:d=4,${counter}`,
    "-vf", "select='not(between(n,41,119))'", "-fps_mode", "vfr", "-g", "30", "-c:v", "libx264", path);
  const video = makeVideo([makeClip(path, 0.2, 3.9, 0, { layout: "fit" })], { width: 480, height: 270 });
  const samples = [2, 14, 20, 42, 53, 54, 68, 110];
  const separate = await singleSeeks(video, samples, dir.path("single"));
  const together = await planningFrames(video, samples, dir.path("all 100%"));
  assert.ok(together);
  assert.equal(together.length, separate.length);
  separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(together[i]!)), `frame ${samples[i]}`));
});

test("sparse moments on -g 30 and 60 fps sources match individual seeks byte for byte", async (t) => {
  const dir = scratchDir("planning-sparse");
  t.after(dir.remove);
  const g30 = dir.path("g30.mp4");
  const fast60 = dir.path("fast60.mp4");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=320x180:r=30:d=12,${counter}`, "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-c:v", "libx264", g30);
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=320x180:r=60:d=6,${counter}`, "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-c:v", "libx264", fast60);

  for (const [label, src, dur, samples] of [
    ["g30", g30, 12, [15, 135, 255, 345]],
    ["60fps", fast60, 6, [0, 45, 90, 150]],
  ] as const) {
    const video = makeVideo([makeClip(src, 0, dur, 0, { layout: "fit" })], { width: 320, height: 180 });
    const separate = await singleSeeks(video, [...samples], dir.path(`${label}-single`));
    const batched = await planningFrames(video, [...samples], dir.path(`${label}-batch`));
    assert.ok(batched, label);
    separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `${label} frame ${samples[i]}`));
  }
});

test("multi-take, multi-source, mixed speeds, duplicates and unsorted samples match individual seeks", async (t) => {
  const dir = scratchDir("planning-multi");
  t.after(dir.remove);
  const a = dir.path("a.mp4");
  const b = dir.path("b.mp4");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=320x180:r=30:d=10,${counter}`, "-g", "150", "-c:v", "libx264", a);
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=320x180:r=30:d=6,${counter}`, "-g", "30", "-c:v", "libx264", b);

  const clips = [
    makeClip(a, 4.17, 7.17, 0, { layout: "fit" }),
    makeClip(a, 7.43, 9.43, 3, { layout: "fit", speed: 2 }),
    makeClip(a, 1.05, 3.05, 4, { layout: "fit" }),
    makeClip(b, 0.5, 3.5, 6, { layout: "fit", speed: 0.5 }),
  ];
  const video = makeVideo(clips, { width: 320, height: 180 });
  const samples = [210, 15, 75, 100, 130, 75, 15, 300];
  const separate = await singleSeeks(video, samples, dir.path("single"));
  const outDir = dir.path("batch");
  const batched = await planningFrames(video, samples, outDir);
  assert.ok(batched);
  assert.equal(batched.length, samples.length);
  separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `sample ${i} (frame ${samples[i]})`));
  // Unique frames written under chronological frame-NNNNNN.jpg names with no stray temp files.
  assert.deepEqual(readdirSync(outDir).sort(), [...new Set(samples)].sort((x, y) => x - y).map((n) => `frame-${String(n).padStart(6, "0")}.jpg`));
});

test("previews with fit backdrop, stepped fill, split layouts, and overlays match individual seeks", async (t) => {
  const dir = scratchDir("planning-preview");
  t.after(dir.remove);
  const src = dir.path("src.mp4");
  const ov = dir.path("ov.png");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=640x360:r=30:d=8,${counter}`, "-g", "90", "-c:v", "libx264", src);
  ffmpeg("-f", "lavfi", "-i", "color=black@0:s=270x480,format=rgba,drawbox=0:60:270:100:color=0xFF7A00@0.8:t=fill:replace=1", "-frames:v", "1", ov);

  const stepped = [
    { t: 2, x: 0.25, y: 0.5, zoom: 1.2, ease: "cut" as const },
    { t: 3.5, x: 0.75, y: 0.4, zoom: 1.2, ease: "cut" as const },
  ];
  const video = makeVideo([
    makeClip(src, 0, 2, 0, { layout: "fit" }),
    makeClip(src, 2, 5, 2, { layout: "fill", focus: stepped }),
    makeClip(src, 5, 7, 5, { layout: "split", focus: [{ t: 5, x: 0.3, y: 0.5, zoom: 1.1 }], focus2: [{ t: 5, x: 0.7, y: 0.5, zoom: 1.2 }] }),
  ], { width: 270, height: 480, scale: 0.25 });

  const samples = [10, 45, 70, 120, 160, 195];
  const separate = await singleSeeks(video, samples, dir.path("single"));
  const drawn = await drawFrames(video, samples.map((n) => n / video.fps), dir.path("drawn"), {});
  separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(drawn[i]!)), `layout frame ${samples[i]}`));

  // Overlay compositing inside planningFrames matches footageFrame with overlay byte for byte.
  const layered = { ...video, layers: [{} as ResolvedVideo["layers"][number]] };
  const overlayMap = new Map(samples.map((n) => [n, ov]));
  const separateOv = await singleSeeks(layered, samples, dir.path("single-ov"), overlayMap);
  const batchedOv = await planningFrames(layered, samples, dir.path("batch-ov"), undefined, overlayMap);
  assert.ok(batchedOv);
  separateOv.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batchedOv[i]!)), `overlay frame ${samples[i]}`));
});

test("offset-timestamp MKV and unindexed MPEG-TS match individual seeks", async (t) => {
  const dir = scratchDir("planning-containers");
  t.after(dir.remove);
  const raw = dir.path("raw.mp4");
  const lateMkv = dir.path("late.mkv");
  const lateTs = dir.path("late.ts");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=320x180:r=30:d=8,${counter}`, "-g", "90", "-c:v", "libx264", raw);
  ffmpeg("-i", raw, "-c", "copy", "-output_ts_offset", "5", lateMkv);
  ffmpeg("-i", raw, "-c", "copy", "-output_ts_offset", "5", lateTs);

  for (const [label, src] of [["mkv", lateMkv], ["ts", lateTs]] as const) {
    const video = makeVideo([makeClip(src, 0.5, 7.5, 0, { layout: "fit" })], { width: 320, height: 180 });
    const samples = [10, 90, 180];
    const separate = await singleSeeks(video, samples, dir.path(`${label}-single`));
    const batched = await planningFrames(video, samples, dir.path(`${label}-batch`));
    assert.ok(batched, label);
    separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `${label} frame ${samples[i]}`));
  }
});

test("single unique frame and time-dependent effects keep individual seeks", async () => {
  const fit = makeClip("unused.mp4", 0, 10, 0, { layout: "fit" });
  const video = makeVideo([fit]);
  assert.equal(await planningFrames(video, [30], "."), undefined);
  assert.equal(await planningFrames(video, [30, 30], "."), undefined);
  const zoom = { ...video, punches: [{ at: 1, amount: 0.1, hold: 0.3 }] };
  assert.equal(await planningFrames(zoom, [20, 30], "."), undefined);
  const moving = makeVideo([makeClip("unused.mp4", 0, 10, 0, {
    layout: "fill",
    focus: [{ t: 0, x: 0.4, y: 0.5 }, { t: 5, x: 0.6, y: 0.5, ease: "smooth" }],
  })]);
  assert.equal(await planningFrames(moving, [20, 30], "."), undefined);
  const graded = makeVideo([makeClip("unused.mp4", 0, 10, 0, {
    layout: "fit",
    grade: [{ start: 0, end: 10, black: 0.02, stretch: 1.05, gamma: 1.05, colour: 1.05 }],
  })]);
  assert.equal(await planningFrames(graded, [20, 30], "."), undefined);
  const layeredNoOverlays = { ...video, layers: [{} as ResolvedVideo["layers"][number]] };
  assert.equal(await planningFrames(layeredNoOverlays, [20, 30], "."), undefined);
});
