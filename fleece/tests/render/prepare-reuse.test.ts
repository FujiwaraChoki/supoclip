import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { delimiter, join } from "node:path";
import { after, before, test } from "node:test";
import { mixSoundtrack } from "../../src/audio/index.ts";
import { createFleece } from "../../src/engine/engine.ts";
import { drawFrames } from "../../src/engine/pictures.ts";
import { prepare } from "../../src/engine/prepare.ts";
import { buildGraph } from "../../src/media/graph.ts";
import { probeDetails } from "../../src/media/probe.ts";
import type { ResolvedVideo } from "../../src/types.ts";
import { ffmpeg, makeClip, makeVideo, scratchDir } from "./media-helpers.ts";

const dir = scratchDir("prepare-reuse-test");
const at = dir.path;

const PICTURE_TEMPLATE = `<template-info name="pic" version="1" min="0.3s" max="6s" use="A picture."></template-info>
<prop name="photo" type="image" required>x</prop>
<example>{ "props": { "photo": "x.png" } }</example>
<scene><img src="{{photo}}"></scene>`;

function findBinary(name: string): string {
  for (const folder of (process.env.PATH ?? "").split(delimiter)) {
    const candidate = join(folder, name);
    if (existsSync(candidate)) return candidate;
  }
  throw new Error(`${name} not found on PATH`);
}

async function countFfprobes<T>(work: () => Promise<T>): Promise<{ result: T; calls: string[] }> {
  const real = findBinary("ffprobe");
  const binDir = at(`bin-${Math.random().toString(36).slice(2, 8)}`);
  const log = join(binDir, "calls.log");
  mkdirSync(binDir, { recursive: true });
  writeFileSync(log, "");
  const wrapper = join(binDir, "ffprobe");
  writeFileSync(wrapper, `#!/bin/sh\nprintf '%s\\n' "$*" >> "${log}"\nexec "${real}" "$@"\n`);
  chmodSync(wrapper, 0o755);
  const oldPath = process.env.PATH ?? "";
  process.env.PATH = `${binDir}${delimiter}${oldPath}`;
  try {
    const result = await work();
    const lines = readFileSync(log, "utf8").split("\n").filter(Boolean);
    return { result, calls: lines };
  } finally {
    process.env.PATH = oldPath;
  }
}

before(() => {
  ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", at("clip.mp4"));
  ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=440:r=48000:d=2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", at("talk.mp4"));
  ffmpeg("-f", "lavfi", "-i", "sine=880:r=44100:d=1", at("music.wav"));
  ffmpeg("-f", "lavfi", "-i", "color=red:s=200x200", "-frames:v", "1", at("photo.png"));
});
after(dir.remove);

test("prepare deduplicates repeated media paths and reuses details across checkPictures and drawFrames", async () => {
  const { result: prepared, calls: prepareCalls } = await countFfprobes(() => prepare({
    fleece: 1,
    size: { width: 540, height: 960 },
    sources: { main: { path: at("clip.mp4") } },
    clips: [{ from: 0, to: 2 }],
    media: [
      { id: "m1", path: at("photo.png"), start: 0, end: 1 },
      { id: "m2", path: at("photo.png"), start: 1, end: 2 },
    ],
    templates: { "pic@1": PICTURE_TEMPLATE },
    scenes: [{ id: "s1", template: "pic@1", start: 0, end: 1, props: { photo: at("photo.png") } }],
    captions: false,
  }, {}));
  assert.deepEqual(prepared.dropped, []);
  assert.ok(prepared.details[at("clip.mp4")]?.videoStream === 0);
  assert.ok(prepared.details[at("photo.png")]?.still === true);
  assert.equal(prepared.probes[at("photo.png")]?.width, 200);
  // 1 probe for clip.mp4 + 2 for photo.png (stream probe + still rotation probe), not repeated for m2 or scene s1.
  assert.equal(prepareCalls.filter((c) => c.includes("clip.mp4")).length, 1);
  assert.equal(prepareCalls.filter((c) => c.includes("photo.png")).length, 2);

  // Reusing prepared.details across multiple rendered frames spawns zero ffprobe processes.
  const bareVideo: ResolvedVideo = { ...prepared.video, layers: [] };
  const { calls: frameCalls } = await countFfprobes(() =>
    drawFrames(bareVideo, [0.1, 0.5, 1.2, 1.8], at("frames"), { details: prepared.details }));
  assert.deepEqual(frameCalls, []);
});

test("buildGraph only probes media overlapping the requested window and reuses supplied details", async () => {
  const clipDetails = await probeDetails(at("clip.mp4"));
  const media: ResolvedVideo["media"] = [
    { id: "later", path: at("does-not-exist.png"), kind: "image", start: 1.5, end: 2, box: { x: 0, y: 0, w: 200, h: 200 }, from: 0, fit: "cover", push: 0, at: { x: 0.5, y: 0.5 }, enter: "cut" },
  ];
  const video = makeVideo([makeClip(at("clip.mp4"), 0, 2, 0)], { width: 540, height: 960, scale: 0.5, media });
  // Frame 0 does not overlap [1.5s, 2.0s), so the non-overlapping media path is never probed.
  const { result: graph, calls } = await countFfprobes(() => buildGraph(video, undefined, { first: 0, frames: 1 }, 2, {
    details: { [at("clip.mp4")]: clipDetails },
  }));
  assert.equal(graph.sources.size, 1);
  assert.strictEqual(graph.sources.get(at("clip.mp4")), clipDetails);
  assert.deepEqual(calls, []);
});

test("mixSoundtrack and engine.render reuse prepared details without extra ffprobe spawns", async () => {
  const project = {
    fleece: 1 as const,
    size: { width: 320, height: 180 },
    sources: { main: { path: at("talk.mp4") } },
    clips: [{ from: 0, to: 2 }],
    audio: { music: { path: at("music.wav"), volume: 0.2, duck: true } },
    captions: false as const,
  };
  const prepared = await prepare(project, {});
  const { calls: mixCalls } = await countFfprobes(() =>
    mixSoundtrack(prepared.video, at("sound.wav"), { cacheDir: at("sounds"), details: prepared.details }));
  assert.deepEqual(mixCalls, []);

  const engine = await createFleece({ threads: 2, cacheDir: at("sounds") });
  try {
    const { calls: renderCalls } = await countFfprobes(() => engine.render(project, at("rendered.mp4"), { preset: "ultrafast" }));
    assert.equal(renderCalls.filter((c) => c.includes("talk.mp4")).length, 1);
    assert.equal(renderCalls.filter((c) => c.includes("music.wav")).length, 1);
  } finally {
    await engine.close();
  }
});
