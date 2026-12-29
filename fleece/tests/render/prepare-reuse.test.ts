import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { prepare } from "../../src/engine/prepare.ts";
import { buildGraph } from "../../src/media/graph.ts";
import { probeDetails } from "../../src/media/probe.ts";
import type { ResolvedVideo } from "../../src/types.ts";
import { ffmpeg, makeClip, makeVideo, scratchDir } from "./media-helpers.ts";

const dir = scratchDir("prepare-reuse-test");
const at = dir.path;

before(() => {
  ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", at("clip.mp4"));
  ffmpeg("-f", "lavfi", "-i", "color=red:s=200x200", "-frames:v", "1", at("photo.png"));
});
after(dir.remove);

test("prepare returns MediaDetails and deduplicates repeated media paths", async () => {
  const prepared = await prepare({
    fleece: 1,
    size: { width: 540, height: 960 },
    sources: { main: { path: at("clip.mp4") } },
    clips: [{ from: 0, to: 2 }],
    media: [
      { id: "m1", path: at("photo.png"), start: 0, end: 1 },
      { id: "m2", path: at("photo.png"), start: 1, end: 2 },
    ],
    captions: false,
  }, {});
  assert.deepEqual(prepared.dropped, []);
  assert.ok(prepared.details[at("clip.mp4")]?.videoStream === 0);
  assert.ok(prepared.details[at("photo.png")]?.still === true);
  assert.equal(prepared.probes[at("photo.png")]?.width, 200);
});

test("buildGraph only probes media overlapping the requested window and reuses supplied details", async () => {
  const clipDetails = await probeDetails(at("clip.mp4"));
  const media: ResolvedVideo["media"] = [
    { id: "later", path: at("does-not-exist.png"), kind: "image", start: 1.5, end: 2, box: { x: 0, y: 0, w: 200, h: 200 }, from: 0, fit: "cover", push: 0, at: { x: 0.5, y: 0.5 }, enter: "cut" },
  ];
  const video = makeVideo([makeClip(at("clip.mp4"), 0, 2, 0)], { width: 540, height: 960, scale: 0.5, media });
  // Frame 0 does not overlap [1.5s, 2.0s), so the non-overlapping media path is never probed.
  const graph = await buildGraph(video, undefined, { first: 0, frames: 1 }, 2, {
    details: { [at("clip.mp4")]: clipDetails },
  });
  assert.equal(graph.sources.size, 1);
  assert.strictEqual(graph.sources.get(at("clip.mp4")), clipDetails);
});
