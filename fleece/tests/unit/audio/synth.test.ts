import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { RATE } from "../../../src/audio/dsp.ts";
import { soundFile } from "../../../src/audio/sounds.ts";
import { SOUND_NAMES, synthesize } from "../../../src/audio/synth.ts";
import { FleeceError } from "../../../src/errors.ts";
import type { SoundName } from "../../../src/types.ts";

const cache = mkdtempSync(join(tmpdir(), "fleece-sounds-"));
after(() => rmSync(cache, { recursive: true, force: true }));

const mono = (name: SoundName): Float64Array => {
  const { left, right } = synthesize(name);
  return left.map((x, i) => (x + right[i]!) / 2);
};
const db = (x: number): number => 20 * Math.log10(x);

/** Share of the energy between two frequencies, from a plain DFT on a logarithmic grid (constant-Q, windowed). */
function centre(signal: Float64Array, from = 0, to = signal.length / RATE): number {
  const part = signal.subarray(Math.round(from * RATE), Math.round(to * RATE));
  let [sum, weighted] = [0, 0];
  for (let f = 40; f < 16_000; f *= 1.06) {
    let [re, im] = [0, 0];
    part.forEach((x, i) => {
      const w = x * Math.sin((Math.PI * (i + 0.5)) / part.length);
      re += w * Math.cos((2 * Math.PI * f * i) / RATE);
      im += w * Math.sin((2 * Math.PI * f * i) / RATE);
    });
    const power = (re * re + im * im) * f; // equal steps in pitch, so weight by bandwidth
    sum += power;
    weighted += power * Math.log(f);
  }
  return Math.exp(weighted / sum);
}
/** Moment of the loudest 10 ms. */
function loudest(signal: Float64Array): number {
  let [best, when] = [0, 0];
  for (let i = 0; i + 480 < signal.length; i += 120) {
    const energy = signal.subarray(i, i + 480).reduce((a, x) => a + x * x, 0);
    if (energy > best) [best, when] = [energy, i / RATE];
  }
  return when;
}

// What each sound has to be: length, peak level, when it is loudest, and where its energy sits.
const EXPECTED: Record<SoundName, { length: [number, number]; peak: [number, number]; loudest: [number, number]; centre: [number, number] }> = {
  pop: { length: [0.1, 0.25], peak: [-10, -6], loudest: [0, 0.02], centre: [400, 1200] },
  tick: { length: [0.03, 0.12], peak: [-16, -10], loudest: [0, 0.01], centre: [2000, 6000] },
  whoosh: { length: [0.4, 0.8], peak: [-13, -8], loudest: [0.18, 0.36], centre: [700, 2600] },
  swoosh: { length: [0.2, 0.45], peak: [-13, -9], loudest: [0.07, 0.18], centre: [2200, 6500] },
  impact: { length: [0.7, 1.3], peak: [-4, -2], loudest: [0, 0.06], centre: [50, 220] },
  riser: { length: [1.4, 1.7], peak: [-13, -9], loudest: [1.2, 1.5], centre: [1200, 8000] },
  ding: { length: [1, 1.8], peak: [-14, -10], loudest: [0, 0.03], centre: [1200, 2200] },
  type: { length: [0.08, 0.16], peak: [-16, -10], loudest: [0, 0.01], centre: [350, 3500] },
  cash: { length: [0.9, 1.6], peak: [-13, -9], loudest: [0.1, 0.25], centre: [2000, 4500] },
  buzz: { length: [0.3, 0.5], peak: [-16, -12], loudest: [0, 0.35], centre: [130, 450] },
  sparkle: { length: [0.8, 1.5], peak: [-17, -13], loudest: [0, 0.4], centre: [2300, 6000] },
  thud: { length: [0.2, 0.4], peak: [-8, -4], loudest: [0, 0.03], centre: [60, 220] },
};

for (const name of SOUND_NAMES) {
  test(`${name} sounds like one`, () => {
    const signal = mono(name);
    const want = EXPECTED[name];
    const within = (what: string, value: number, [low, high]: [number, number]) => assert.ok(value >= low && value <= high, `${what} is ${value.toFixed(3)}, expected ${low} to ${high}`);
    within("length", signal.length / RATE, want.length);
    const { left, right } = synthesize(name);
    const peak = left.reduce((m, x, i) => Math.max(m, Math.abs(x), Math.abs(right[i]!)), 0);
    within("peak", db(peak), want.peak);
    within("loudest moment", loudest(signal), want.loudest);
    within("spectral centre", centre(signal), want.centre);
    assert.ok(Math.abs(signal.reduce((a, b) => a + b, 0) / signal.length) < 1e-4, "no DC");
    assert.ok(Math.abs(signal[0]!) < 0.02 && Math.abs(signal.at(-1)!) < 1e-4, "starts and ends without a click");
  });
}

test("the riser climbs and the cash register rings after its drawer", () => {
  const riser = mono("riser");
  assert.ok(centre(riser, 1, 1.4) > 1.6 * centre(riser, 0.3, 0.7));
  const cash = mono("cash");
  const energy = (a: number, b: number) => cash.subarray(a * RATE, b * RATE).reduce((s, x) => s + x * x, 0);
  assert.ok(energy(0.11, 0.21) > 4 * energy(0, 0.1) && energy(0, 0.1) > 0);
});

test("the same name gives the same file, made once, also when asked for many times at once", async () => {
  const paths = await Promise.all(Array.from({ length: 8 }, () => soundFile("pop", cache)));
  assert.equal(new Set(paths).size, 1);
  assert.deepEqual(readdirSync(cache).filter((f) => f.startsWith("pop")).length, 1);
  const made = statSync(paths[0]!).mtimeMs;
  const other = await soundFile("pop", join(cache, "second"));
  assert.deepEqual(readFileSync(other), readFileSync(paths[0]!));
  await soundFile("pop", cache);
  assert.equal(statSync(paths[0]!).mtimeMs, made);
});

test("a path passes through; a wrong name gets the nearest right one", async () => {
  assert.equal(await soundFile(import.meta.filename, cache), import.meta.filename);
  const problem = async (name: string) => soundFile(name, cache).then(() => assert.fail(), (e: FleeceError) => e.problems[0]!);
  assert.match((await problem("wosh")).fix, /^Use "whoosh"/);
  assert.equal((await problem("wosh")).code, "unknown-sound");
  assert.equal((await problem("sounds/boom.wav")).code, "media-not-found");
  assert.equal((await problem("toString")).code, "unknown-sound");
});
