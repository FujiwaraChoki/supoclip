import assert from "node:assert/strict";
import { test } from "node:test";
import type { Band } from "../../../src/capture/bands.ts";
import { overlayChains } from "../../../src/media/graph.ts";
import type { ResolvedLayer, ResolvedVideo } from "../../../src/types.ts";

const video = (width = 1080, height = 1920, fps = 30, layers: ResolvedLayer[] = []) =>
  ({ width, height, fps, layers }) as ResolvedVideo;

const layer = (templateId: string, start: number, end: number, html = ""): ResolvedLayer =>
  ({ id: templateId, kind: "scene", template: { id: templateId }, start, end, expanded: { html } }) as ResolvedLayer;

test("overlayChains converts unique overlay frames once before fps and blends directly in yuv420", () => {
  const chains = overlayChains(video(), "[footage]", 1, [{ from: 0, to: 120, top: 0, bottom: 1920 }], 120, "7.1.6");
  const joined = chains.join(";");
  assert.doesNotMatch(joined, /format=gbrp\[below/, "footage stays in yuv420p");
  assert.doesNotMatch(joined, /concat=/, "single band skips concat");
  assert.doesNotMatch(joined, /\[footage\]format=yuv420p,split=/, "single band skips footage split");
  assert.doesNotMatch(joined, /format=gray/, "luma uses yuv444p so zscale keeps BT.709 limited range on FFmpeg 6.1 and 7.1");
  assert.match(joined, /scale=iw\/2:ih\/2:flags=area/, "chroma keeps exact 2x2 box averaging");
  assert.ok(joined.indexOf("mergeplanes=") < joined.indexOf("fps=30:start_time=0"), "the merged picture is held by reference");
  assert.match(joined, /overlay=0:0:format=yuv420:alpha=straight:eof_action=pass/);
});

test("older or unknown FFmpeg builds time the final sample before merging planes", () => {
  for (const version of ["6.1.1", "7.0", "unknown"]) {
    const joined = overlayChains(video(), "[footage]", 1, [{ from: 0, to: 120, top: 0, bottom: 1920 }], 120, version).join(";");
    assert.match(joined, /\[b0a\]fps=30:start_time=0,trim=start_frame=0:end_frame=120,settb=1\/30,setpts=N,extractplanes=a\[b0al\]/);
    assert.match(joined, /format=yuv444p,fps=30:start_time=0,trim=start_frame=0:end_frame=120,settb=1\/30,setpts=N,extractplanes=y\[b0y\]/);
    assert.match(joined, /format=yuv444p,fps=30:start_time=0,trim=start_frame=0:end_frame=120,settb=1\/30,setpts=N,extractplanes=u\+v\[b0u\]\[b0v\]/);
    assert.ok(joined.lastIndexOf("fps=") < joined.indexOf("mergeplanes="), version);
  }
});

test("overlayChains splits, time-trims, and crops distant bands separately instead of converting their union", () => {
  const bands: Band[] = [
    { from: 0, to: 90, top: 200, bottom: 560 },
    { from: 120, to: 240, top: 1250, bottom: 1530 },
  ];
  const chains = overlayChains(video(), "[footage]", 1, bands, 300);
  const joined = chains.join(";");
  assert.match(joined, /\[1:v:0\]split=2\[raw0\]\[raw1\]/);
  assert.match(joined, /\[raw0\]trim=end=3\.016667,crop=1080:360:0:200,format=gbrap,split=3\[b0a\]\[b0b\]\[b0c\]/);
  assert.match(joined, /\[raw1\]trim=start=3\.983333:end=8\.016667,crop=1080:280:0:1250,format=gbrap,split=3\[b1a\]\[b1b\]\[b1c\]/);
  assert.doesNotMatch(joined, /crop=1080:1330/, "never crops or converts the bounding union of distant bands");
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
  // Band 0 on strip track (track 1): intersects [100,768] with [543,768] -> even [542,768] via 1px top pad.
  assert.match(joined, /\[1:v:1\]split=2\[raw0\]\[raw2\]/);
  assert.match(joined, /\[raw0\]trim=end=0\.350000,pad=540:226:0:1:color=black@0,crop=540:226:0:0,format=gbrap,split=3\[b0a\]\[b0b\]\[b0c\]/);
  assert.match(joined, /overlay=0:542:format=yuv420:alpha=straight:eof_action=pass/);
  // Band 2 on strip track: crops directly to [580,720] (140 rows, offset 37 in strip) with 15-frame dual-track lead.
  assert.match(joined, /\[raw2\]trim=start=0\.816667,crop=540:140:0:37,format=gbrap,split=3\[b2a\]\[b2b\]\[b2c\]/);
  assert.match(joined, /overlay=0:580:format=yuv420:alpha=straight:eof_action=pass/);
  // Band 1 on full track (track 0): single band on track 0, no split, cropped to [100,768].
  assert.match(joined, /\[1:v:0\]trim=end=1\.350000,crop=540:668:0:100,format=gbrap,split=3\[b1a\]\[b1b\]\[b1c\]/);
  assert.match(joined, /overlay=0:100:format=yuv420:alpha=straight:eof_action=pass/);
});

test("overlayChains keeps the original scale gbrp path for bands with continuous animations like wave or data-loop", () => {
  const bands: Band[] = [
    { from: 0, to: 90, top: 200, bottom: 1400 },
    { from: 90, to: 180, top: 1200, bottom: 1400 },
  ];
  const waveChains = overlayChains(video(1080, 1920, 30, [layer("wave@1", 0, 3)]), "[footage]", 1, bands, 180).join(";");
  // Band 0 (0..3s) overlaps wave@1 -> keeps exact original scale gbrp path (no zscale).
  const band0End = waveChains.indexOf("[done0]");
  assert.doesNotMatch(waveChains.slice(0, band0End), /zscale/);
  assert.match(waveChains, /\[rows0\]crop=1080:1200:0:200,scale=in_color_matrix=bt709:in_range=tv:flags=bicubic\+accurate_rnd\+full_chroma_int,format=gbrp\[below0\]/);
  assert.match(waveChains, /\[below0\]\[above0\]overlay=format=gbrp:alpha=straight:eof_action=pass,scale=out_color_matrix=bt709:out_range=tv:flags=bicubic\+accurate_rnd\+full_chroma_int,format=yuv420p\[blended0\]/);
  // Band 1 (3..6s) is after wave@1 -> uses alpha-weighted yuv420.
  assert.match(waveChains, /\[below1\]\[above1\]overlay=0:1200:format=yuv420:alpha=straight:eof_action=pass\[done1\]/);

  const loopChains = overlayChains(video(1080, 1920, 30, [layer("custom@1", 0, 6, '<div data-loop="float"></div>')]), "[footage]", 1, [
    { from: 0, to: 180, top: 0, bottom: 1920 },
  ], 180).join(";");
  assert.doesNotMatch(loopChains, /zscale/);
  assert.match(loopChains, /scale=in_color_matrix=bt709:in_range=tv:flags=bicubic\+accurate_rnd\+full_chroma_int,format=gbrp\[below0\]/);
  assert.doesNotMatch(loopChains, /\[under0\]/, "full-frame continuous band skips redundant second overlay");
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
