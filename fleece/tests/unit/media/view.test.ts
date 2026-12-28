import assert from "node:assert/strict";
import { test } from "node:test";
import { chooseSteps, type View } from "../../../src/media/view.ts";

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
