import assert from "node:assert/strict";
import { test } from "node:test";
import type { Band } from "../../../src/capture/bands.ts";
import { overlayChains } from "../../../src/media/graph.ts";
import type { ResolvedVideo } from "../../../src/types.ts";

const video = (width = 1080, height = 1920, fps = 30) => ({ width, height, fps }) as ResolvedVideo;

test("overlayChains converts unique overlay frames once before fps and blends directly in yuv420", () => {
  const chains = overlayChains(video(), "[footage]", 1, [{ from: 0, to: 120, top: 0, bottom: 1920 }], 120);
  const joined = chains.join(";");
  assert.doesNotMatch(joined, /format=gbrp\[below/, "footage stays in yuv420p");
  assert.doesNotMatch(joined, /concat=/, "single band skips concat");
  assert.doesNotMatch(joined, /\[footage\]format=yuv420p,split=/, "single band skips footage split");
  assert.ok(joined.indexOf("mergeplanes=") < joined.indexOf("fps=30:start_time=0"), "alpha-weighted yuva420p conversion runs before fps");
  assert.match(joined, /overlay=0:0:format=yuv420:alpha=straight:eof_action=pass/);
});

test("overlayChains intersects strip bounds and aligns odd strip rows to even output chroma rows", () => {
  const strip = { top: 543, height: 225 };
  const bands: Band[] = [
    { from: 0, to: 10, top: 100, bottom: 768, strip },
    { from: 10, to: 40, top: 100, bottom: 768 },
    { from: 40, to: 90, top: 580, bottom: 720, strip },
  ];
  const chains = overlayChains(video(540, 960), "[footage]", 1, bands, 90);
  const joined = chains.join(";");
  // Strip track (track 1) intersects [100,768] with [543,768] -> [543,768], expanded to even [542,768] via 1px top pad.
  assert.match(joined, /\[1:v:1\]pad=540:226:0:1:color=black@0,crop=540:226:0:0,split/);
  assert.match(joined, /overlay=0:542:format=yuv420:alpha=straight:eof_action=pass/);
  assert.match(joined, /overlay=0:580:format=yuv420:alpha=straight:eof_action=pass/);
  // Full track (track 0) crops to [100,768] before converting.
  assert.match(joined, /\[1:v:0\]crop=540:668:0:100,split/);
  assert.match(joined, /overlay=0:100:format=yuv420:alpha=straight:eof_action=pass/);
});

test("overlayChains passes blank and empty-intersection stretches through untouched", () => {
  const empty = overlayChains(video(540, 960), "[footage]", 1, [], 30).join(";");
  assert.doesNotMatch(empty, /overlay=/);
  assert.match(empty, /\[part0\]trim=start_frame=0:end_frame=30,settb=1\/30,setpts=N\[done0\]/);

  const disjoint = overlayChains(video(540, 960), "[footage]", 1, [
    { from: 10, to: 20, top: 100, bottom: 200, strip: { top: 600, height: 200 } },
  ], 30).join(";");
  assert.doesNotMatch(disjoint, /overlay=/);
  assert.match(disjoint, /concat=n=3:v=1:a=0/);
});
