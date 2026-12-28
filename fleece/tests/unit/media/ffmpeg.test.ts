import assert from "node:assert/strict";
import { test } from "node:test";
import { usefulLine } from "../../../src/media/ffmpeg.ts";

test("the quoted line is the cause, not its consequences", () => {
  assert.equal(
    usefulLine(`[mov,mp4 @ 0x55d] moov atom not found
[in#0 @ 0x55e] Error opening input: Invalid data found when processing input
Error opening input file broken.mp4.
Error opening input files: Invalid data found when processing input`),
    "moov atom not found",
  );
  assert.equal(
    usefulLine(`[AVFilterGraph @ 0x1] No such filter: 'zscale'\nError initializing complex filters.\nConversion failed!\n`),
    "No such filter: 'zscale'",
  );
  assert.equal(usefulLine("Conversion failed!"), "Conversion failed!");
  assert.equal(usefulLine(""), "no message");
});
