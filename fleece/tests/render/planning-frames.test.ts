import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { drawFrames } from "../../src/engine/pictures.ts";
import { fileUrl, runFfmpeg } from "../../src/media/ffmpeg.ts";
import { buildGraph } from "../../src/media/graph.ts";
import { probeDetails } from "../../src/media/probe.ts";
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
    const separate = await drawFrames(video, samples.map((n) => n / video.fps), dir.path(`${label}-single`), {});
    const batched = await planningFrames(video, [...samples], dir.path(`${label}-batch`), { details: { [src]: await probeDetails(src) } });
    assert.ok(batched, label);
    separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `${label} frame ${samples[i]}`));
  }
});

test("10-bit PQ HDR planning frames match individual seeks byte for byte across GOPs", async (t) => {
  const dir = scratchDir("planning-hdr");
  t.after(dir.remove);
  const hdr = dir.path("hdr.mp4");
  const patches = [195, 509, 573, 723].map((y, i) => `if(between(X,${i * 80},${i * 80 + 79}),${y},`).join("");
  ffmpeg(
    "-f", "lavfi", "-i",
    `testsrc2=s=320x180:r=30:d=5,format=yuv420p10le,geq=lum='clip(lum(X,Y)*2+${patches}64)))),64,940)':cb='cb(X,Y)':cr='cr(X,Y)',setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv`,
    "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "keyint=60:min-keyint=60:scenecut=0:log-level=error",
    "-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
    hdr,
  );
  const info = await probeDetails(hdr);
  assert.equal(info.hdr, true);
  const video = makeVideo([makeClip(hdr, 0, 5, 0, { layout: "fit" })], { width: 320, height: 180 });
  const samples = [5, 25, 45, 75, 115, 140];
  const separate = await drawFrames(video, samples.map((n) => n / video.fps), dir.path("single"), {});
  const batched = await planningFrames(video, samples, dir.path("batch"), undefined, { [hdr]: info });
  assert.ok(batched);
  separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `HDR frame ${samples[i]}`));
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
    const separate = await drawFrames(video, samples.map((n) => n / video.fps), dir.path(`${label}-single`), {});
    const batched = await planningFrames(video, samples, dir.path(`${label}-batch`));
    assert.ok(batched, label);
    separate.forEach((file, i) => assert.ok(readFileSync(file).equals(readFileSync(batched[i]!)), `${label} frame ${samples[i]}`));
  }
});

test("when sound outlasts picture, late samples hold the final frame identically to a one-pass render", async (t) => {
  const dir = scratchDir("planning-short-video");
  t.after(dir.remove);
  const path = dir.path("short-picture.mp4");
  // 30 s of audio, picture ends at 29.2 s with -g 30: seeking directly to 29.375 s would decode no frames.
  ffmpeg(
    "-f", "lavfi", "-i", `testsrc2=s=320x180:r=30:d=29.2,${counter}`,
    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=30",
    "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
    "-c:a", "aac", path,
  );
  const video = makeVideo([makeClip(path, 0, 30, 0, { layout: "fit" })], { width: 320, height: 180 });
  const samples = [Math.round(25.625 * 30), Math.round(28.125 * 30), Math.round(29.375 * 30)];

  // One-pass reference starting before the picture ends so tpad holds the final frame to 29.375 s.
  const first = samples[0]!, last = samples.at(-1)!;
  const refGraph = await buildGraph(video, undefined, { first, frames: last - first + 1, samples }, 1);
  const refDir = dir.path("one-pass");
  await runFfmpeg([
    "-filter_complex_threads", "1", ...refGraph.inputs,
    "-filter_complex", [...refGraph.chains, "[picture]scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc:flags=accurate_rnd,format=yuvj420p[still]"].join(";"),
    "-map", "[still]", "-frames:v", String(samples.length), "-fps_mode", "passthrough", "-c:v", "mjpeg", "-q:v", "2",
    "-f", "image2", "-start_number", "0", fileUrl(`${refDir}-%d.jpg`),
  ]);

  const batched = await planningFrames(video, samples, dir.path("batch"));
  assert.ok(batched);
  assert.equal(batched.length, samples.length);
  samples.forEach((n, i) => {
    assert.ok(readFileSync(`${refDir}-${i}.jpg`).equals(readFileSync(batched[i]!)), `frame ${n}`);
  });
});

test("non-planning shapes, duplicates, and time-dependent effects keep individual seeks", async () => {
  const fit = makeClip("unused.mp4", 0, 10, 0, { layout: "fit" });
  const video = makeVideo([fit]);
  assert.equal(await planningFrames(video, [30], "."), undefined);
  assert.equal(await planningFrames(video, [30, 30], "."), undefined);
  assert.equal(await planningFrames(video, [60, 30], "."), undefined);
  const zoom = { ...video, punches: [{ at: 1, amount: 0.1, hold: 0.3 }] };
  assert.equal(await planningFrames(zoom, [20, 30], "."), undefined);
  assert.equal(await planningFrames(makeVideo([fit, { ...fit, start: 10, end: 20 }]), [20, 30], "."), undefined);
  const abort = new AbortController();
  abort.abort(new Error("cancelled"));
  await assert.rejects(planningFrames(video, [10, 40], ".", abort.signal), /cancelled/);
});
