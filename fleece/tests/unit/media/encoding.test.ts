import assert from "node:assert/strict";
import { availableParallelism } from "node:os";
import { test } from "node:test";
import { encodingFor } from "../../../src/media/render.ts";

test("the default H.264 profile shares threads across concurrent stages up to 1080p", () => {
  const hd = 1080 * 1920;
  const args = ["-preset", "superfast", "-bf", "0", "-mbtree", "1", "-rc-lookahead", "10",
    "-x264-params", "subme=0:weightp=1:qcomp=0.45:aq-strength=0.75"];
  assert.deepEqual(encodingFor(hd, {}), encodingFor(hd, { threads: Math.min(4, availableParallelism()) }));
  assert.deepEqual(encodingFor(hd, { crf: 21 }).args, args);
  assert.deepEqual(encodingFor(hd, { crf: 22 }).args, [
    "-preset", "superfast", "-bf", "2", "-mbtree", "1", "-rc-lookahead", "10",
    "-x264-params", "subme=0:b-adapt=0:weightp=0:weightb=0",
  ]);
  for (const [threads, decoder, each] of [[4, 2, 1], [2, 1, 1], [1, 1, 1], [8, 4, 2], [3, 2, 1]] as const) {
    assert.deepEqual(encodingFor(hd, { threads }), { decoder, filters: each, encoder: each, args });
  }
  assert.deepEqual(encodingFor(4 * hd, { threads: 4 }), { decoder: 4, filters: 4, encoder: 4, args });
  assert.deepEqual(encodingFor(hd, { threads: 3, preset: "fast" }), {
    decoder: 3, filters: 3, encoder: 3, args: ["-preset", "fast", "-bf", "2"],
  });
});
