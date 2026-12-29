import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { detectFaces, detectShotsAndFaces } from "../../src/analyze/faces.ts";
import { detectShots } from "../../src/analyze/shots.ts";
import { analyze } from "../../src/cli/media-commands.ts";
import { FleeceError } from "../../src/errors.ts";
import { ffmpeg } from "./media-helpers.ts";

const W = 160, H = 90, FPS = 30;
let dir = "";
before(async () => { dir = await mkdtemp(join(tmpdir(), "fleece-analyze-")); });
after(() => rm(dir, { recursive: true, force: true }));

/** A made-up place: coloured blobs, different for every seed. */
function place(seed: number, x: number, y: number): [number, number, number] {
  const wave = (k: number) => 127 + 60 * Math.sin((x + seed * 97) / (9 + k * 5) + k) + 60 * Math.cos((y * (1 + (seed % 3)) + seed * 31) / (7 + k * 4) + seed);
  return [wave(1), wave(2 + (seed % 2)), wave(3)];
}

interface Look { seed: number; pan?: number; light?: number; flash?: boolean; ball?: number }

async function film(name: string, frames: number, look: (n: number) => Look): Promise<string> {
  const path = join(dir, `${name}.mp4`);
  const ffmpeg = spawn("ffmpeg", ["-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", `${W}x${H}`, "-r", String(FPS), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", path], { stdio: ["pipe", "inherit", "inherit"] });
  for (let n = 0; n < frames; n++) {
    const { seed, pan = 0, light = 1, flash = false, ball } = look(n);
    const pixels = Buffer.alloc(W * H * 3, flash ? 250 : 0);
    if (!flash) for (let i = 0; i < W * H; i++) {
      const x = i % W, y = Math.floor(i / W);
      const colour = ball !== undefined && Math.hypot(x - ball, y - 45) < 32 ? [235, 60, 40] : place(seed, x + pan, y);
      colour.forEach((c, k) => { pixels[i * 3 + k] = Math.min(255, c * light); });
    }
    ffmpeg.stdin.write(pixels);
  }
  ffmpeg.stdin.end();
  assert.equal(await new Promise((resolve) => ffmpeg.once("close", resolve)), 0);
  return path;
}

const starts = async (path: string, options = {}) => (await detectShots(path, options)).map((s) => Math.round(s.start * FPS));

test("text detection gets the same BGR frames as a separate seek, without changing shots or faces", async () => {
  const path = await film("text", 155, (n) => ({ seed: n < 47 ? 1 : 4, pan: n * 2 }));
  const signal = new AbortController().signal;
  await analyze.run([path], { dir }, signal);
  const read = (suffix: string) => readFile(join(dir, "text." + suffix));
  const shots = await read("shots.json"), faces = await read("faces.json");
  for (const step of [1, 1.5, 1.123]) {
    const args = { dir, "writing-step": String(step) };
    await analyze.run([path], args, signal);
    const raw = ffmpeg("-threads", "2", "-ss", (step / 2).toFixed(3), "-i", path, "-an",
      "-vf", `fps=${(1 / step).toFixed(6)}:round=down:start_time=0,scale=480:270`, "-pix_fmt", "bgr24", "-f", "rawvideo", "-");
    assert.ok(raw.length >= 2 * 480 * 270 * 3);
    assert.ok(raw.equals(await read("writing.bgr")), `interval ${step}`);
    assert.ok(shots.equals(await read("shots.json")) && faces.equals(await read("faces.json")));
    await assert.rejects(analyze.run([path], args, signal), { code: "EEXIST" });
    assert.ok(raw.equals(await read("writing.bgr")));
    await rm(join(dir, "text.writing.bgr"));
  }
  await assert.rejects(analyze.run([path], { dir, "writing-step": "0" }, signal), FleeceError);
});

test("hard cuts are found on the exact frame, and shots cover the whole file", async () => {
  const path = await film("cuts", 90, (n) => ({ seed: n < 25 ? 1 : n < 61 ? 2 : 5 }));
  const shots = await detectShots(path);
  assert.deepEqual(shots.map((s) => Math.round(s.start * FPS)), [0, 25, 61]);
  assert.ok(Math.abs((shots.at(-1)?.end ?? 0) - 3) < 0.01);
  shots.slice(1).forEach((s, i) => assert.equal(s.start, shots[i]?.end));
});

test("a range is analysed in source seconds", async () => {
  const path = await film("range", 90, (n) => ({ seed: n < 25 ? 1 : n < 61 ? 2 : 5 }));
  assert.deepEqual(await starts(path, { from: 1, to: 2.5 }), [30, 61]);
});

test("a thumbnail scan preserves both shot times and the worker's individual JPEGs", async () => {
  const path = await film("strip", 93, (n) => ({ seed: n < 21 ? 3 : n < 63 ? 6 : 2, pan: n * 0.5 }));
  const signal = new AbortController().signal;
  const options = { dir, "no-faces": true, thumbnails: true };
  const result = await analyze.run([path], options, signal);
  const strip = join(dir, "strip.thumbnails.mjpeg");
  assert.equal(result.data.thumbnails, strip);
  assert.deepEqual(JSON.parse(await readFile(join(dir, "strip.shots.json"), "utf8")), await detectShots(path));
  const reference = execFileSync("ffmpeg", [
    "-nostdin", "-v", "error", "-threads", "3", "-i", path, "-an", "-sn",
    "-vf", "fps=2:start_time=0,scale=480:-2", "-q:v", "4", "-threads", "1", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1",
  ]);
  assert.ok(reference.length > 0);
  assert.ok(reference.equals(await readFile(strip)));
  await assert.rejects(analyze.run([path], options, signal), { code: "EEXIST" });
  assert.ok(reference.equals(await readFile(strip)));
  await assert.rejects(analyze.run([path], { thumbnails: true }, signal), FleeceError);
});

test("flashes and strobes are not cuts, but a cut hidden by a flash is one", async () => {
  assert.deepEqual(await starts(await film("flash", 60, (n) => ({ seed: 1, flash: n === 20 || n === 40 || n === 41 }))), [0]);
  assert.deepEqual(await starts(await film("strobe", 60, (n) => ({ seed: 1, light: n > 15 && n % 4 < 2 ? 1.8 : 0.7 }))), [0]);
  const hidden = await starts(await film("flashcut", 60, (n) => ({ seed: n < 32 ? 1 : 4, flash: n === 30 || n === 31 })));
  assert.equal(hidden.length, 2);
  assert.ok((hidden[1] ?? 0) >= 30 && (hidden[1] ?? 0) <= 32);
});

test("whip pans, fast objects and fades are not cuts", async () => {
  assert.deepEqual(await starts(await film("whip", 60, (n) => ({ seed: 2, pan: 420 / (1 + Math.exp(-(n - 30) / 3)) }))), [0]);
  assert.deepEqual(await starts(await film("ball", 60, (n) => ({ seed: 3, ball: (n % 30) * 14 - 40 }))), [0]);
  assert.deepEqual(await starts(await film("fade", 60, (n) => ({ seed: 1, light: Math.min(1, n / 20) }))), [0]);
});

test("cuts are found in dark footage and during a pan", async () => {
  assert.deepEqual(await starts(await film("dark", 60, (n) => ({ seed: n < 30 ? 1 : 2, light: 0.15 }))), [0, 30]);
  assert.deepEqual(await starts(await film("pancut", 60, (n) => ({ seed: n < 30 ? 1 : 5, pan: n * 6 }))), [0, 30]);
});

test("an unreadable file is a clear problem", async () => {
  for (const detect of [detectShots, detectShotsAndFaces]) {
    await assert.rejects(detect(join(dir, "missing.mp4")), (error) => error instanceof FleeceError && error.problems[0]?.code === "media-unreadable");
  }
});

test("no faces are reported where there are none, at the asked rate", async () => {
  const samples = await detectFaces(await film("empty", 60, () => ({ seed: 1 })), { rate: 5 });
  assert.equal(samples.length, 10);
  assert.ok(Math.abs((samples[1]?.t ?? 0) - 0.2) < 0.01);
  assert.ok(samples.every((s) => s.faces.length === 0));
});

test("shots and faces found in one reading are the ones found one after the other", async () => {
  // Long and quick enough that both views print their frame times at the same moment, again and again.
  const path = await film("both", 400, (n) => ({ seed: 1 + Math.floor(n / 45), pan: n }));
  const shots = await detectShots(path);
  assert.ok(shots.length > 5);
  assert.deepEqual(await detectShotsAndFaces(path), { shots, faces: await detectFaces(path, { shots }) });
  const span = { from: 2, to: 5 };
  const part = await detectShots(path, span);
  assert.deepEqual(await detectShotsAndFaces(path, span), { shots: part, faces: await detectFaces(path, { ...span, shots: part }) });
});
