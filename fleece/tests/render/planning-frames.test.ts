import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { drawFrames } from "../../src/engine/pictures.ts";
import { planningFrames } from "../../src/media/render.ts";
import { counter, ffmpeg, makeClip, makeVideo, scratchDir } from "./media-helpers.ts";

test("one planning pass gives the same JPEGs as separate seeks, including frames held between cuts", async (t) => {
  const dir = scratchDir("planning");
  t.after(dir.remove);
  const path = dir.path("source.mp4");
  ffmpeg("-f", "lavfi", "-i", `testsrc2=s=640x360:r=60:d=4,${counter}`,
    "-vf", "select='not(between(n,41,119))'", "-fps_mode", "vfr", "-g", "30", "-c:v", "libx264", path);
  const video = makeVideo([makeClip(path, 0.2, 3.9, 0, { layout: "fit" })], { width: 480, height: 270 });
  const samples = [2, 14, 20, 42, 53, 54, 68, 110];
  const separate = await drawFrames(video, samples.map((n) => n / video.fps), dir.path("single"), {});
  const together = await planningFrames(video, samples, dir.path("all 100%"));
  assert.ok(together);
  assert.equal(together.length, separate.length);
  separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(together[i]!)), `frame ${samples[i]}`));
});

test("a high frame rate source can make even a two-second gap too costly to decode", async (t) => {
  const dir = scratchDir("planning");
  t.after(dir.remove);
  const path = dir.path("fast.mp4");
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=60:d=3", "-g", "30", "-c:v", "libx264", path);
  const video = makeVideo([makeClip(path, 0, 3, 0, { layout: "fit" })]);
  assert.equal(await planningFrames(video, [0, 60], dir.path("sparse")), undefined);
  assert.ok(await planningFrames(video, [0, 30], dir.path("nearby")));
});

test("sparse moments and time-dependent effects keep individual seeks", async () => {
  const fit = makeClip("unused.mp4", 0, 10, 0, { layout: "fit" });
  const video = makeVideo([fit]);
  assert.equal(await planningFrames(video, [0, 180], "."), undefined);
  assert.equal(await planningFrames(video, [30, 30], "."), undefined);
  const zoom = { ...video, punches: [{ at: 1, amount: 0.1, hold: 0.3 }] };
  assert.equal(await planningFrames(zoom, [20, 30], "."), undefined);
  assert.equal(await planningFrames(makeVideo([fit, { ...fit, start: 10, end: 20 }]), [20, 30], "."), undefined);
});
