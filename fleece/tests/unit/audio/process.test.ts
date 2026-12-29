import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { RATE } from "../../../src/audio/dsp.ts";
import {
  limitCuesInPlace,
  lufsFromStepEnergies,
  masterLimitToWav,
  measureLoudness,
  measureStoreLoudness,
  measureTruePeak,
  mixMusicInto,
  mixMusicStoreInto,
  readWav48kStereo,
  StereoStore,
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
  // Per ITU-R BS.1770-4, the -0.691 dB offset cancels K-weighting gain at 1 kHz so a 0 dBFS stereo 1 kHz sine reads ~0 LUFS.
  const fullScale = sineStereo(2, 1000, 1.0);
  const m = measureLoudness(fullScale, true);
  assert.ok(Math.abs(m.lufs - 0) < 0.05, `1 kHz 0 dBFS stereo = ${m.lufs} LUFS`);
  assert.ok(Math.abs(m.truePeak - 0) < 0.02, `1 kHz truePeak = ${m.truePeak} dBTP`);
  // Shifting gain by -14 dB via stepEnergies matches exact -14 dB shift.
  const shifted = lufsFromStepEnergies(m.stepEnergies, 10 ** (-14 / 20));
  assert.ok(Math.abs(shifted - (m.lufs - 14)) < 1e-6);
  assert.equal(lufsFromStepEnergies(m.stepEnergies, 0), -Infinity);
});

test("4x true-peak detector catches inter-sample peaks between 48 kHz samples", () => {
  // 12 kHz sine sampled at pi/4 phase has sample peak = 0.7071 (-3.01 dBFS) but true peak = 1.0 (0.00 dBTP).
  const isp = sineStereo(0.5, 12_000, 1.0, Math.PI / 4);
  // Smooth edges so sample-0 discontinuity does not add Gibbs overshoot.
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
  // First 1 s: steady key at 0.16 (expected gain = (0.04/0.16)^0.75 = 0.35355 = -9.03 dB); second 1 s: silence.
  for (let f = 0; f < RATE; f++) { key[f << 1] = 0.16; key[(f << 1) + 1] = 0.16; }
  const music = new Float32Array(frames * 2).fill(0.5);
  const mix = new Float32Array(key);
  mixMusicInto(mix, music, { gain: 1, loopFrames: 0, fadeIn: 0, fadeOut: 0, duck: true });
  // Subtract key to inspect ducked music.
  const duckedSteady = (mix[(RATE - 100) << 1]! - key[(RATE - 100) << 1]!) / 0.5;
  assert.ok(Math.abs(duckedSteady - 0.353553) < 0.002, `steady duck gain = ${duckedSteady}`);
  const releasedEnd = (mix[(frames - 100) << 1]! - key[(frames - 100) << 1]!) / 0.5;
  assert.ok(Math.abs(releasedEnd - 1.0) < 0.002, `released gain = ${releasedEnd}`);
});

test("cue lookahead limiter holds peaks at or below the limit across chunk boundaries", () => {
  // Span > 2 chunks (CHUNK = 65536 frames) with sharp peaks near chunk boundary.
  const frames = 140_000;
  const buf = new Float32Array(frames * 2);
  for (const pos of [100, 65_530, 65_540, 100_000]) {
    for (let k = 0; k < 200; k++) {
      const v = 1.8 * Math.sin(k * 0.2);
      buf[(pos + k) << 1] = v;
      buf[((pos + k) << 1) + 1] = v;
    }
  }
  limitCuesInPlace(buf, 0.6, 2, 80);
  let peak = 0;
  for (let i = 0; i < buf.length; i++) peak = Math.max(peak, Math.abs(buf[i]!));
  assert.ok(peak <= 0.6005 && peak > 0.55, `cue peak = ${peak}`);
});

test("24-bit WAV write/read round-trip and true-peak mastering limiter preserve length and ceiling", async () => {
  const path = join(dir, "roundtrip.wav");
  const src = sineStereo(2, 440, 0.5);
  await writeWav24(path, src, 1.0);
  const back = await readWav48kStereo(path);
  assert.ok(back);
  assert.equal(back.length, src.length);
  let maxErr = 0;
  for (let i = 0; i < src.length; i++) maxErr = Math.max(maxErr, Math.abs(src[i]! - back[i]!));
  assert.ok(maxErr < 1e-6, `24-bit roundtrip maxErr = ${maxErr}`);

  const silentPath = join(dir, "silent.wav");
  await writeSilentWav24(silentPath, 4800);
  const silent = await readWav48kStereo(silentPath);
  assert.equal(silent?.length, 4800 * 2);
  assert.equal(silent!.reduce((m, x) => Math.max(m, Math.abs(x)), 0), 0);

  // Master limiter on 2s multi-chunk signal boosted +9 dB above -1.9 dBTP ceiling.
  const limPath = join(dir, "limited.wav");
  const limit = 10 ** (-1.9 / 20);
  const res = await masterLimitToWav(src, 9, limit, limPath);
  assert.ok(res.truePeak <= -1.85 && res.truePeak > -2.1, `limited truePeak = ${res.truePeak} dBTP`);
  const limited = await readWav48kStereo(limPath);
  assert.equal(limited?.length, src.length);
  assert.ok(measureTruePeak(limited!) <= -1.85);
});

test("readWav48kStereo reads bounded frame slices and leaves mono and non-WAV files to FFmpeg", async () => {
  const stereoPath = join(dir, "long-stereo.wav");
  await writeWav24(stereoPath, sineStereo(2, 440, 0.4), 1.0);
  const slice = await readWav48kStereo(stereoPath, 1200);
  assert.equal(slice?.length, 1200 * 2);

  // Non-WAV file returns undefined after header check.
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
});

test("disk-backed StereoStore matches in-memory processing across chunks and honors abort signals", async () => {
  // 2 seconds spans > 1 CHUNK_FRAMES (65536), exercising chunk boundaries in file-backed mode.
  const src = sineStereo(2, 440, 0.5);
  const musSrc = sineStereo(0.7, 880, 0.25);
  const memMix = StereoStore.fromArray(new Float32Array(src));
  const memMus = StereoStore.fromArray(new Float32Array(musSrc));
  const diskMix = await StereoStore.create(src.length >>> 1, join(dir, "mix.f32"), true);
  const diskMus = await StereoStore.create(musSrc.length >>> 1, join(dir, "mus.f32"), true);
  try {
    await diskMix.write(0, src);
    await diskMus.write(0, musSrc);
    const opts = { gain: 0.5, loopFrames: Math.round(0.7 * RATE), fadeIn: 0.1, fadeOut: 0.1, duck: true };
    await mixMusicStoreInto(memMix, memMus, musSrc.length >>> 1, opts);
    await mixMusicStoreInto(diskMix, diskMus, musSrc.length >>> 1, opts);
    const [mMem, mDisk] = [
      await measureStoreLoudness(memMix, memMix.frames, true),
      await measureStoreLoudness(diskMix, diskMix.frames, true),
    ];
    assert.ok(Math.abs(mMem.lufs - mDisk.lufs) < 1e-6, `LUFS mem=${mMem.lufs} disk=${mDisk.lufs}`);
    assert.ok(Math.abs(mMem.truePeak - mDisk.truePeak) < 1e-6, `TP mem=${mMem.truePeak} disk=${mDisk.truePeak}`);

    const limit = 10 ** (-1.9 / 20);
    const [limMem, limDisk] = [
      await masterLimitToWav(memMix, 8, limit, join(dir, "lim-mem.wav")),
      await masterLimitToWav(diskMix, 8, limit, join(dir, "lim-disk.wav")),
    ];
    assert.ok(Math.abs(limMem.lufs - limDisk.lufs) < 1e-6);
    assert.ok(Math.abs(limMem.truePeak - limDisk.truePeak) < 1e-6);
    const [wMem, wDisk] = [await readWav48kStereo(join(dir, "lim-mem.wav")), await readWav48kStereo(join(dir, "lim-disk.wav"))];
    assert.deepEqual(wDisk, wMem);
  } finally {
    await Promise.all([diskMix.close(), diskMus.close()]);
  }

  // Aborted signals must immediately reject in writers and mastering limiter.
  const aborted = AbortSignal.abort(new Error("cancelled"));
  await assert.rejects(() => writeSilentWav24(join(dir, "aborted-silent.wav"), RATE, aborted), /cancelled/);
  await assert.rejects(() => writeWav24(join(dir, "aborted-wav.wav"), src, 1, aborted), /cancelled/);
  await assert.rejects(() => masterLimitToWav(src, 6, 0.8, join(dir, "aborted-lim.wav"), aborted), /cancelled/);
});
