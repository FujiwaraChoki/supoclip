import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { readFrames, readViews, type Frame } from "../../src/analyze/frames.ts";

let dir = "";
before(async () => { dir = await mkdtemp(join(tmpdir(), "fleece-frames-")); });
after(() => rm(dir, { recursive: true, force: true }));

/** Solid-colour synthetic H.264 clip so letterboxed picture pixels stay cleanly above 0 while padded bars stay 0. */
async function clip(name: string, width: number, height: number, frames = 6): Promise<string> {
  const path = join(dir, `${name}.mp4`);
  const child = spawn("ffmpeg", [
    "-v", "error", "-y", "-threads", "1",
    "-f", "lavfi", "-i", `color=c=0x4080c0:s=${width}x${height}:r=30:d=${(frames / 30).toFixed(4)}`,
    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", path,
  ], { stdio: "inherit" });
  assert.equal(await new Promise((resolve) => child.once("close", resolve)), 0);
  return path;
}

function assertLetterboxBars(frame: Frame, width: number, height: number, wantW: number, wantH: number): void {
  assert.deepEqual(frame.picture, { width: wantW, height: wantH });
  assert.equal(frame.pixels.length, width * height * 3);
  // Picture interior must carry the non-black colour.
  const mid = (Math.floor(wantH / 2) * width + Math.floor(wantW / 2)) * 3;
  assert.ok((frame.pixels[mid]! + frame.pixels[mid + 1]! + frame.pixels[mid + 2]!) > 150, "picture should be non-black");
  // Right letterbox bar (portrait inputs).
  for (let y = 0; y < height; y++) {
    for (let x = wantW; x < width; x++) {
      const i = (y * width + x) * 3;
      assert.equal(frame.pixels[i]! | frame.pixels[i + 1]! | frame.pixels[i + 2]!, 0, `non-zero right bar at (${x},${y})`);
    }
  }
  // Bottom letterbox bar (landscape inputs).
  for (let y = wantH; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 3;
      assert.equal(frame.pixels[i]! | frame.pixels[i + 1]! | frame.pixels[i + 2]!, 0, `non-zero bottom bar at (${x},${y})`);
    }
  }
}

test("letterboxed portrait, landscape and square frames pad cleanly across multi-chunk reads", async () => {
  const portrait = await clip("portrait", 180, 320, 4);
  const landscape = await clip("landscape", 320, 180, 4);
  const square = await clip("square", 240, 240, 4);

  const pFrames: Frame[] = [];
  for await (const frame of readFrames(portrait, { width: 640, height: 640, letterbox: true })) pFrames.push(frame);
  assert.equal(pFrames.length, 4);
  assertLetterboxBars(pFrames[0]!, 640, 640, 360, 640);
  assertLetterboxBars(pFrames.at(-1)!, 640, 640, 360, 640);

  const lFrames: Frame[] = [];
  for await (const frame of readFrames(landscape, { width: 640, height: 640, letterbox: true })) lFrames.push(frame);
  assert.equal(lFrames.length, 4);
  assertLetterboxBars(lFrames[0]!, 640, 640, 640, 360);
  assertLetterboxBars(lFrames.at(-1)!, 640, 640, 640, 360);

  const sFrames: Frame[] = [];
  for await (const frame of readFrames(square, { width: 640, height: 640, letterbox: true })) sFrames.push(frame);
  assert.equal(sFrames.length, 4);
  assertLetterboxBars(sFrames[0]!, 640, 640, 640, 640);
});

async function collect(frames: AsyncIterable<Frame>): Promise<Frame[]> {
  const out: Frame[] = [];
  for await (const frame of frames) out.push(frame);
  return out;
}

test("readViews delivers stretched and letterboxed views concurrently with exact timing", async () => {
  const path = await clip("both", 180, 320, 30);
  const [small, large] = readViews(path, [
    { width: 64, height: 36 },
    { width: 640, height: 640, letterbox: true, select: "select='isnan(prev_selected_t)+gte(t-prev_selected_t,0.1950)'" },
  ], {});
  const [s, l] = await Promise.all([collect(small!), collect(large!)]);
  assert.equal(s.length, 30);
  assert.equal(l.length, 5);
  assert.ok(s.every((f) => f.pixels.length === 64 * 36 * 3 && f.picture.width === 64 && f.picture.height === 36));
  assert.ok(s.slice(1).every((f, i) => f.t > s[i]!.t));
  assertLetterboxBars(l[0]!, 640, 640, 360, 640);
  assert.ok(Math.abs(l[1]!.t - 0.2) < 0.01);
});

test("readViews handles empty views and early cancellation", async () => {
  const path = await clip("cancel", 160, 90, 30);
  assert.deepEqual(readViews(path, [], {}), []);
  const controller = new AbortController();
  const seen: Frame[] = [];
  for await (const frame of readFrames(path, { width: 64, height: 36, signal: controller.signal })) {
    seen.push(frame);
    if (seen.length === 2) break;
  }
  assert.equal(seen.length, 2);
});
