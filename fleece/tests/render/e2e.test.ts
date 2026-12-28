import assert from "node:assert/strict";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { FleeceError } from "../../src/errors.ts";
import { createFleece, loadProject, type Model, type Fleece, type Progress, type RenderResult } from "../../src/index.ts";
import { counter, ffmpeg, ffprobe, readCounter, rgbFrame, scratchDir } from "./media-helpers.ts";

const dir = scratchDir("e2e-test");
const at = dir.path;
// Its own, so that nobody else's render is taken for something left behind.
process.env.TMPDIR = at("tmp");
mkdirSync(at("tmp"));
const FPS = 30, W = 540, H = 960;
/** Frames of the footage at which a beep starts. The second clip begins at 3 s and makes the later one land at 2.5 s. */
const BEEPS = [36, 105];
const TALK = "so this tiny room costs $900 every single month and people still line up".split(" ");

let fleece: Fleece;
let first: RenderResult;
const progress: Progress[] = [];

const html = (scenes: string): string => `<fleece size="${W}x${H}" fps="${FPS}">
  <source src="talk.mp4" words="talk.words.json" />
  <clip from="0s" to="2s" focus="0.5 0.5" />
  <clip from="3s" to="4.5s" focus="0.5 0.5" />
  ${scenes}
  <captions style="caption-pop@1" position="bottom" highlight="@w4" />
  <audio sfx="off" />
</fleece>`;
const STAT = '<scene id="price" use="versus@1" region="top" from="0.6s" to="2.6s" left="Room" left_value="$900" right="House" right_value="$400" winner="left" at-left="0.7s" at-left_value="0.7s" at-right="0.7s" at-right_value="0.7s" at-winner="0.8s" evidence="screen: a price list, Room $900, House $400" />';

before(async () => {
  const beep = BEEPS.map((frame) => `between(t,${frame / FPS},${frame / FPS + 0.1})`).join("+");
  ffmpeg("-f", "lavfi", "-i", `color=black:s=${W}x${H}:r=${FPS}:d=5,${counter}`, "-f", "lavfi", "-i", `aevalsrc='0.3*sin(2*PI*1000*t)*(${beep})':s=48000:d=5`,
    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", "-g", "100", "-c:a", "aac", at("talk.mp4"));
  writeFileSync(at("talk.words.json"), JSON.stringify(TALK.map((text, i) => ({ text, start: i * 0.32, end: i * 0.32 + 0.3 }))));
  writeFileSync(at("video.html"), html(STAT));
  fleece = await createFleece({ concurrency: 2, threads: 4, cacheDir: at("cache") });
  first = await fleece.render(at("video.html"), at("one.mp4"), { strict: true, onProgress: (p) => progress.push(p) });
});
after(async () => {
  await fleece?.close();
  dir.remove();
});

/** Pixels of the theme's yellow in a horizontal band of one frame. The footage is black and white. */
function yellow(path: string, frame: number, from = 0, to = 1): number {
  const rgb = rgbFrame(path, frame);
  let count = 0;
  for (let i = Math.round(from * H) * W * 3; i < to * H * W * 3; i += 3) if (rgb[i]! > 180 && rgb[i + 1]! > 140 && rgb[i + 2]! < 90) count++;
  return count;
}

/** Seconds at which the sound sets in. */
function onsets(path: string): number[] {
  const raw = ffmpeg("-i", path, "-ac", "1", "-ar", "48000", "-f", "f32le", "-");
  const samples = new Float32Array(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength));
  const loud = 0.25 * samples.reduce((max, v) => Math.max(max, Math.abs(v)), 0);
  const found: number[] = [];
  let last = -Infinity;
  samples.forEach((v, i) => {
    if (Math.abs(v) < loud) return;
    if (i - last > 4800) found.push(i / 48000);
    last = i;
  });
  return found;
}

test("video.html becomes an mp4 with the right frames, length and versions", () => {
  assert.deepEqual([first.frames, first.duration, first.dropped, first.problems], [105, 3.5, [], []]);
  const { streams, format } = ffprobe(at("one.mp4"), "stream=codec_name,width,height,pix_fmt,nb_read_frames:format=duration");
  const [video, audio] = streams;
  assert.deepEqual([video.codec_name, video.width, video.height, video.pix_fmt, video.nb_read_frames], ["h264", W, H, "yuv420p", "105"]);
  assert.equal(audio.codec_name, "aac");
  assert.ok(Math.abs(Number(format.duration) - 3.5) < 0.03, format.duration);
  assert.match(first.versions.chrome!, /\d/);
  assert.match(first.versions.ffmpeg, /\d/);
  assert.deepEqual(Object.keys(first.versions.templates).sort(), ["caption-pop@1", "versus@1"]);
  assert.ok(first.timings.total >= first.timings.encode && first.timings.encode > 0);
});

test("every frame shows its moment of the footage, and the sound stays with it", () => {
  // The middle of the picture, where neither the scene nor the captions are.
  const frames = readCounter(at("one.mp4"), "crop=iw:ih/16:0:ih/2");
  assert.deepEqual(frames, [...Array(60).keys(), ...Array.from({ length: 45 }, (_, i) => 90 + i)]);
  const heard = onsets(at("one.mp4"));
  assert.equal(heard.length, BEEPS.length, String(heard));
  heard.forEach((time, i) => assert.ok(Math.abs(time - frames.indexOf(BEEPS[i]!) / FPS) < 0.02, `beep ${i} at ${time}`));
});

test("the scene and the captions are there exactly when they should be", () => {
  const top = (seconds: number): number => yellow(at("one.mp4"), Math.round(seconds * FPS), 0, 0.45);
  assert.equal(top(0.5), 0);
  assert.equal(top(0.75), 0, "its colour lands at 0.8 s");
  assert.ok(top(1.5) > 2000, `${top(1.5)} yellow pixels`);
  assert.ok(top(2.4) > 2000);
  assert.equal(top(2.6), 0);
  // "costs" is the important word, said from 1.28 s to 1.58 s; the other words are white.
  assert.ok(yellow(at("one.mp4"), 42, 0.55) > 100);
  assert.equal(yellow(at("one.mp4"), 12, 0.55), 0);
});

test("a second render gives the same picture", async () => {
  await fleece.render(at("video.html"), at("two.mp4"));
  const hashes = (path: string) => ffmpeg("-i", path, "-map", "0:v", "-f", "framemd5", "-").toString();
  assert.equal(hashes(at("two.mp4")), hashes(at("one.mp4")));
});

test("progress only goes up and ends at 1", () => {
  assert.deepEqual([...new Set(progress.map((p) => p.stage))], ["prepare", "draw", "encode"]);
  progress.forEach((p, i) => assert.ok(i === 0 || p.progress >= progress[i - 1]!.progress, `${progress[i - 1]?.progress} then ${p.progress}`));
  assert.equal(progress.at(-1)!.progress, 1);
});

test("a scene whose text is cut off is left out; strict refuses to render", async () => {
  writeFileSync(at("bad.html"), html(`${STAT}
  <scene id="broken" use="cut@1" region="center" from="2.7s" to="3.4s" title="Hello" />
  <template-file src="cut.html" />`));
  writeFileSync(at("cut.html"), `<template-info name="cut" version="1" kind="scene" min="0.3s" max="6s" regions="top center" use="Never."></template-info>
<prop name="title" type="text" max="20" required>Words.</prop>
<example duration="2">{ "props": { "title": "Hello" } }</example>
<style>.box { width: 200px; height: 60px; overflow: hidden } .big { font-size: 200px; white-space: nowrap }</style>
<scene><div class="box"><div class="big">{{title}}</div></div></scene>`);
  const { dropped, problems, frames } = await fleece.render(at("bad.html"), at("bad.mp4"));
  assert.deepEqual([dropped, frames], [["broken"], 105]);
  const error = problems.find((p) => p.severity === "error")!;
  assert.equal(error.scene, "broken");
  assert.match(error.where, /bad\.html:6/);
  assert.ok(existsSync(at("bad.mp4")));

  const refused = fleece.render(at("bad.html"), at("strict.mp4"), { strict: true });
  await assert.rejects(refused, (e) => e instanceof FleeceError && e.problems.some((p) => p.scene === "broken"));
  assert.ok(!existsSync(at("strict.mp4")));
});

for (const stage of ["draw", "encode"] as const) {
  test(`stopping while it is at "${stage}" leaves nothing behind, and the engine goes on working`, async () => {
    const stop = new AbortController();
    const job = fleece.render(at("video.html"), at("stopped.mp4"), {
      signal: stop.signal, onProgress: (p) => { if (p.stage === stage) stop.abort(new Error("enough")); },
    });
    await assert.rejects(job, /enough/);
    assert.deepEqual(readdirSync(at(".")).filter((name) => name.includes("stopped")), []);
    assert.deepEqual(readdirSync(at("tmp")).filter((name) => name.startsWith("fleece-render-")), []);
    assert.equal((await fleece.check(at("video.html"))).ok, true);
  });
}

test("preview draws the frames of the finished video", async () => {
  const { out, moments } = await fleece.preview(at("video.html"), at("sheet.jpg"), { at: [0.3, 1.5], framesDir: at("frames") });
  assert.deepEqual([out, moments], [at("sheet.jpg"), [{ time: 0.3, label: "" }, { time: 1.5, label: "price" }]]);
  const [, shown] = readdirSync(at("frames")).sort().map((name) => `${at("frames")}/${name}`);
  assert.ok(yellow(shown!, 0, 0, 0.45) > 2000);
});

test("the output may not replace the footage", async () => {
  await assert.rejects(fleece.render(at("video.html"), at("talk.mp4")), (e) => e instanceof FleeceError && e.problems[0]!.code === "output-is-source");
});

test("a model plans from pictures of the bare cut, and reviews pictures of the result", async () => {
  const { project } = await loadProject(at("video.html"));
  const pictures: string[] = [];
  const answers: Record<string, unknown> = {
    plan: {
      subjects: [{ picture: 1, left: 60, top: 20, right: 80, bottom: 60 }], spelling: [], moments: [], key_words: [], punches: [],
      scenes: [{ template: "steps@1", start_word: 8, end_word: 13, props: [], items: [[8, "Every month"], [11, "People"], [12, "Line up"]].map(([word, label]) => ({ word, props: [{ name: "label", value: label }] })), seen_on: "speech", evidence: "every single month and people still line up" }],
    },
    review: { score: 7, defects: [{ time: 2, kind: "timing", severity: "minor", what: "Late.", shown: "", fix: "Start it earlier.", scene: "steps1" }] },
  };
  const model: Model = async ({ step, text, images = [] }) => {
    if (step === "plan") assert.match(text, /by number and second: 1 at 0\.5/);
    assert.ok(images.length > 0);
    for (const { path } of images) {
      assert.ok(existsSync(path));
      pictures.push(path);
    }
    return { json: answers[step] };
  };
  const planned = await fleece.plan({ ...project!, clips: [{ from: 0, to: 5 }] }, model);
  assert.deepEqual([planned.problems, planned.project.scenes?.map((s) => [s.id, (s.props.items as { label: string }[]).map((item) => item.label)])], [[], [["steps1", ["Every month", "People", "Line up"]]]]);
  assert.deepEqual(planned.project.sources.main?.subjects?.map((s) => s.x), [0.6]);
  assert.equal((await fleece.check(planned.project)).ok, true);
  const { score, defects } = await fleece.review(planned.project, model);
  assert.deepEqual([score, defects[0]?.scene], [7, "steps1"]);
  assert.ok(pictures.every((path) => !existsSync(path)), "the pictures are gone afterwards");
});
