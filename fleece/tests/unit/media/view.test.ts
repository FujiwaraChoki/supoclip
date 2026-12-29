import assert from "node:assert/strict";
import { test } from "node:test";
import { constant, ramp } from "../../../src/media/motion.ts";
import type { MediaDetails } from "../../../src/media/probe.ts";
import { chooseSteps, still, viewFilters, type View } from "../../../src/media/view.ts";

test("only a native-size SDR camera glide uses two cubic resizes", () => {
  const base: MediaDetails = {
    width: 1080, height: 1920, frameWidth: 1080, frameHeight: 1920, pixelFormat: "yuv420p",
    matrix: "bt709", range: "tv", rotation: 0, fps: 30, duration: 1, videoStream: 0,
    alpha: false, still: false, hdr: false, noIndex: false, hasVideo: true, hasAudio: true,
  };
  const moving = { ...still, zoom: ramp(30, 1, 1.1) };
  const filters = (changes: Partial<MediaDetails>) => viewFilters({ ...base, ...changes }, moving, 1080, 1920, 30, 0, 30);
  assert.match(filters({}), /flags=bicubic:param0=0:param1=0\.7/);
  for (const change of [{ hdr: true }, { alpha: true }, { still: true }, { pixelFormat: "yuv420p10le" },
    { range: "pc" }, { matrix: "bt601" }, { width: 1920 }, { frameHeight: 1080 }] as const) {
    const graph = filters(change);
    assert.doesNotMatch(graph, /flags=bicubic:param0=0:param1=0\.7/);
    if (!("hdr" in change)) assert.match(graph, /flags=bicubic\+accurate_rnd\+full_chroma_int/);
    if ((graph.match(/scale=/g) ?? []).length > 1) assert.match(graph, /flags=lanczos\+accurate_rnd/);
  }
  assert.match(viewFilters(base, still, 1080, 1920, 30, 0, 30), /flags=bicubic\+accurate_rnd/);
});

test("moving camera steps in even increments stay within a small fraction of a pixel of where they belong", () => {
  for (const out of [240, 540, 608, 1080, 1920]) {
    // Source pixels per output pixel: a landscape video cropped upright, one shown as it is, 4K, and a small one.
    for (const density of [607.5 / 1080, 1, 1215 / 1080, 2, 0.35]) {
      for (const [zoom, drift] of [[1.05, 0], [1.05, 0.03], [1.4, 0.2], [1.001, 0.001], [3.2, 0.1]] as const) {
        const views: View[] = Array.from({ length: 50 }, (_, f) => {
          const span = (out * density) / (1 + ((zoom - 1) * f) / 49);
          return { near: (out * density - span) / 2 + (drift * span * f) / 49, span };
        });
        const { canvas, allSingle, steps } = chooseSteps(views, out);
        steps.forEach(({ window, at: [a, b, c], size: [first, second], single }, f) => {
          const { near, span } = views[f]!;
          const s1 = 65536 / Math.round((65536 * window) / first);
          const s2 = allSingle ? 1 : 65536 / Math.round((65536 * canvas) / second);
          // Follow both edges of the view through crop, scale, crop, optional second scale, crop.
          const place = (x: number): number => ((x - a) * s1 - b) * s2 - c;
          const where = `${out} px, density ${density}, zoom ${zoom}, frame ${f}`;
          assert.ok(Math.abs(place(near)) < 0.08 && Math.abs(place(near + span) - out) < 0.08, `${where}: ${place(near)} and ${place(near + span)}`);
          assert.ok([window, canvas, a, b, c, first, second].every((v) => v % 2 === 0), where);
          assert.ok(b >= 0 && b + canvas <= first, where);
          if (allSingle) {
            assert.equal(canvas, out, where);
            assert.equal(c, 0, where);
          } else if (single) {
            assert.equal(second, canvas, where);
            assert.ok(c >= 0 && c + out <= canvas, where);
          } else {
            assert.ok(c >= 4 && c + out <= second - 4, where);
          }
        });
      }
    }
  }
});

test("zoomed camera paths bypass the second scale and isolate crop commands per filter chain", () => {
  const base: MediaDetails = {
    width: 1080, height: 1920, frameWidth: 1080, frameHeight: 1920,
    matrix: "bt709", range: "tv", rotation: 0, fps: 30, duration: 2, videoStream: 0,
    alpha: false, still: false, hdr: false, noIndex: false, hasVideo: true, hasAudio: true,
  };
  // A zoom well away from 1:1 resolves most frames in one resize and emits unique sendcmd targets per call.
  const zoomed = { ...still, zoom: ramp(60, 1.15, 1.35) };
  const a = viewFilters(base, zoomed, 1080, 1920, 60, 0, 30);
  const b = viewFilters(base, zoomed, 1080, 1920, 60, 0, 30);
  const idA = /crop@(v\d+)=/.exec(a)?.[1];
  const idB = /crop@(v\d+)=/.exec(b)?.[1];
  assert.ok(idA && idB && idA !== idB, `expected distinct crop instance names, got ${idA} and ${idB}`);
  assert.match(a, new RegExp(`sendcmd=c='[^']*crop@${idA} `));

  // A zoom range where every frame fits in one resize drops the second scale altogether.
  const pureSingle = { x: constant(0.5), y: constant(0.5), zoom: ramp(10, 1.38, 1.395), punch: constant(1) };
  const singleGraph = viewFilters(base, pureSingle, 1080, 1920, 10, 0, 30);
  assert.equal((singleGraph.match(/scale=/g) ?? []).length, 1, singleGraph);

  // A pure pan at a fixed zoom reuses one static scale size without sendcmd or per-frame scale setup.
  const purePan = { x: ramp(30, 0.45, 0.55), y: constant(0.5), zoom: constant(1.27), punch: constant(1) };
  const panGraph = viewFilters(base, purePan, 1080, 1920, 30, 0, 30);
  assert.equal((panGraph.match(/scale=/g) ?? []).length, 1, panGraph);
  assert.doesNotMatch(panGraph, /sendcmd=|eval=frame/);

  // A single-frame preview emits no sendcmd and keeps the exact geometry of that frame.
  const preview = viewFilters(base, zoomed, 1080, 1920, 60, 59, 30);
  assert.doesNotMatch(preview, /sendcmd=/);
});
