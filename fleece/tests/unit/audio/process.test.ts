import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { RATE } from "../../../src/audio/dsp.ts";
import {
  lufsFromStepEnergies,
  measureLoudness,
  measureTruePeak,
  mixMusicInto,
  readWav48kStereo,
  writeSilentWav24,
  writeWav24,
} from "../../../src/audio/process.ts";

const dir = mkdtempSync(join(tmpdir(), "fleece-audio-proc-"));
after(() => rmSync(dir, { recursive: true, force: true }));

const sineStereo = (seconds: number, hz: number, amp: number, phase = 0): Float32Array => {
  const frames = Math.round(seconds * RATE);
  const buf = new Float32Array(frames * 2);
  for (let i = 0; i < frames; i++) {
    const v = amp * Math.sin((2 * Math.PI * hz * i) / RATE + phase);
    buf[i << 1] = v;
    buf[(i << 1) + 1] = v;
  }
  return buf;
};

test("ITU-R BS.1770-4 loudness matches reference 1 kHz stereo tone and scales linearly with gain", () => {
  const fullScale = sineStereo(2, 1000, 1.0);
  const m = measureLoudness(fullScale, true);
  assert.ok(Math.abs(m.lufs - 0) < 0.05, `1 kHz 0 dBFS stereo = ${m.lufs} LUFS`);
  assert.ok(Math.abs(m.truePeak - 0) < 0.02, `1 kHz truePeak = ${m.truePeak} dBTP`);
  const shifted = lufsFromStepEnergies(m.stepEnergies, 10 ** (-14 / 20));
  assert.ok(Math.abs(shifted - (m.lufs - 14)) < 1e-6);
  assert.equal(lufsFromStepEnergies(m.stepEnergies, 0), -Infinity);
});

test("4x true-peak detector catches inter-sample peaks between 48 kHz samples", () => {
  const isp = sineStereo(0.5, 12_000, 1.0, Math.PI / 4);
  for (let i = 0; i < 480; i++) {
    const g = i / 480;
    isp[i << 1] = isp[i << 1]! * g;
    isp[(i << 1) + 1] = isp[(i << 1) + 1]! * g;
    const j = (isp.length >>> 1) - 1 - i;
    isp[j << 1] = isp[j << 1]! * g;
    isp[(j << 1) + 1] = isp[(j << 1) + 1]! * g;
  }
  let samplePeak = 0;
  for (let i = 0; i < isp.length; i++) samplePeak = Math.max(samplePeak, Math.abs(isp[i]!));
  assert.ok(20 * Math.log10(samplePeak) < -2.9);
  const tp = measureTruePeak(isp);
  assert.ok(Math.abs(tp - 0) < 0.05, `12 kHz ISP truePeak = ${tp} dBTP`);
});

test("sidechain ducking matches FFmpeg sidechaincompress static gain curve and release", () => {
  const frames = RATE * 2;
  const key = new Float32Array(frames * 2);
  for (let f = 0; f < RATE; f++) { key[f << 1] = 0.16; key[(f << 1) + 1] = 0.16; }
  const music = new Float32Array(frames * 2).fill(0.5);
  const mix = new Float32Array(key);
  mixMusicInto(mix, music, { gain: 1, loopFrames: 0, fadeIn: 0, fadeOut: 0, duck: true });
  const duckedSteady = (mix[(RATE - 100) << 1]! - key[(RATE - 100) << 1]!) / 0.5;
  assert.ok(Math.abs(duckedSteady - 0.353553) < 0.002, `steady duck gain = ${duckedSteady}`);
  const releasedEnd = (mix[(frames - 100) << 1]! - key[(frames - 100) << 1]!) / 0.5;
  assert.ok(Math.abs(releasedEnd - 1.0) < 0.002, `released gain = ${releasedEnd}`);
});

test("24-bit WAV write/read round-trip, bounded slices, mono fallback, and abort handling", async () => {
  const path = join(dir, "roundtrip.wav");
  const src = sineStereo(2, 440, 0.5);
  await writeWav24(path, src, 1.0);
  const back = await readWav48kStereo(path);
  assert.ok(back);
  assert.equal(back.length, src.length);
  let maxErr = 0;
  for (let i = 0; i < src.length; i++) maxErr = Math.max(maxErr, Math.abs(src[i]! - back[i]!));
  assert.ok(maxErr < 1e-6, `24-bit roundtrip maxErr = ${maxErr}`);

  const slice = await readWav48kStereo(path, 1200);
  assert.equal(slice?.length, 1200 * 2);

  const silentPath = join(dir, "silent.wav");
  await writeSilentWav24(silentPath, 4800);
  const silent = await readWav48kStereo(silentPath);
  assert.equal(silent?.length, 4800 * 2);
  assert.equal(silent!.reduce((m, x) => Math.max(m, Math.abs(x)), 0), 0);

  const notWav = join(dir, "not.wav");
  writeFileSync(notWav, Buffer.alloc(1024, 0x42));
  assert.equal(await readWav48kStereo(notWav, 100), undefined);

  // Mono 48 kHz WAV returns undefined so FFmpeg performs standard SQRT1_2 stereo upmix.
  const monoPath = join(dir, "mono48.wav");
  const monoHdr = Buffer.alloc(44 + 480 * 2);
  monoHdr.write("RIFF", 0); monoHdr.writeUInt32LE(36 + 480 * 2, 4); monoHdr.write("WAVEfmt ", 8);
  monoHdr.writeUInt32LE(16, 16); monoHdr.writeUInt16LE(1, 20); monoHdr.writeUInt16LE(1, 22);
  monoHdr.writeUInt32LE(RATE, 24); monoHdr.writeUInt32LE(RATE * 2, 28); monoHdr.writeUInt16LE(2, 32); monoHdr.writeUInt16LE(16, 34);
  monoHdr.write("data", 36); monoHdr.writeUInt32LE(480 * 2, 40);
  writeFileSync(monoPath, monoHdr);
  assert.equal(await readWav48kStereo(monoPath, 480), undefined);

  const aborted = AbortSignal.abort(new Error("cancelled"));
  await assert.rejects(() => writeSilentWav24(join(dir, "aborted-silent.wav"), RATE, aborted), /cancelled/);
  await assert.rejects(() => writeWav24(join(dir, "aborted-wav.wav"), src, 1, aborted), /cancelled/);
});
