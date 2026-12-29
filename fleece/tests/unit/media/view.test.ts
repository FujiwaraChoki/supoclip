import assert from "node:assert/strict";
import { test } from "node:test";
import { ramp } from "../../../src/media/motion.ts";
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
    assert.match(filters(change), /flags=lanczos\+accurate_rnd/);
  }
  assert.match(viewFilters(base, still, 1080, 1920, 30, 0, 30), /flags=bicubic\+accurate_rnd/);
});

test("two scalings in even steps put a moving camera within a small fraction of a pixel of where it belongs", () => {
  for (const out of [240, 540, 608, 1080, 1920]) {
    // Source pixels per output pixel: a landscape video cropped upright, one shown as it is, 4K, and a small one.
    for (const density of [607.5 / 1080, 1, 1215 / 1080, 2, 0.35]) {
      for (const [zoom, drift] of [[1.05, 0], [1.05, 0.03], [1.4, 0.2]] as const) {
        const views: View[] = Array.from({ length: 50 }, (_, f) => {
          const span = (out * density) / (1 + ((zoom - 1) * f) / 49);
          return { near: (out * density - span) / 2 + (drift * span * f) / 49, span };
        });
        const { window, canvas, steps } = chooseSteps(views, out);
        steps.forEach(({ at: [a, b, c], size: [first, second] }, f) => {
          const { near, span } = views[f]!;
          // Follow both edges of the view through crop, scale, crop, scale, crop.
          const place = (x: number): number => (((x - a) * first) / window - b) * (second / canvas) - c;
          const where = `${out} px, density ${density}, zoom ${zoom}, frame ${f}`;
          assert.ok(Math.abs(place(near)) < 0.08 && Math.abs(place(near + span) - out) < 0.08, `${where}: ${place(near)} and ${place(near + span)}`);
          assert.ok([window, canvas, a, b, c, first, second].every((v) => v % 2 === 0), where);
          assert.ok(b >= 0 && b + canvas <= first && c > 0 && c + out < second, where);
        });
      }
    }
  }
});
