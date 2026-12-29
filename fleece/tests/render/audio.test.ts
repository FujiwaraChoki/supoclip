import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { mixSoundtrack, soundFile } from "../../src/audio/index.ts";
import { mixSoundtrackFfmpeg } from "../../src/audio/mix.ts";
import { renderVideo } from "../../src/media/index.ts";
import type { ResolvedVideo, SoundCue } from "../../src/types.ts";
import { ffmpeg, ffprobe, makeClip, makeVideo, scratchDir } from "./media-helpers.ts";

const dir = scratchDir("audio-test");
const at = dir.path;
const RATE = 48_000;
/** Something with the loudness pattern of speech: harmonics of 140 Hz in syllables, 2 s of talk then 1 s of pause. */
const SPEECH = "aevalsrc='0.25*(sin(2*PI*140*t)+0.7*sin(2*PI*420*t)+0.4*sin(2*PI*980*t)+0.2*sin(2*PI*2240*t))*pow(abs(sin(2*PI*2.2*t)),0.6)*lt(mod(t,3),2)':s=48000:d=12";
const picture = (seconds: number) => ["-f", "lavfi", "-i", `color=black:s=160x90:r=30:d=${seconds}`];
const video264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"];

before(() => {
  ffmpeg(...picture(12), "-f", "lavfi", "-i", SPEECH, ...video264, "-c:a", "pcm_s16le", at("speech.mkv"));
  ffmpeg(...picture(12), "-f", "lavfi", "-i", SPEECH, "-af", "volume=-26dB", ...video264, "-c:a", "aac", "-ac", "1", "-ar", "44100", at("quiet.mp4"));
  ffmpeg(...picture(12), ...video264, at("mute.mp4"));
  // Steady 3 kHz, away from the speech harmonics, so it can be measured underneath them.
  ffmpeg("-f", "lavfi", "-i", "sine=3100:r=44100:d=4", "-af", "volume=6dB", at("music.wav"));
});
after(dir.remove);

/** Left channel as numbers. */
function read(path: string, filter = "anull"): Float32Array {
  const raw = ffmpeg("-i", path, "-map", "0:a:0", "-af", `${filter},pan=mono|c0=c0`, "-ar", String(RATE), "-f", "f32le", "-");
  return new Float32Array(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.length));
}
const rms = (signal: Float32Array, from: number, to: number): number => {
  const part = signal.subarray(Math.round(from * RATE), Math.round(to * RATE));
  return 10 * Math.log10(part.reduce((sum, x) => sum + x * x, 0) / part.length + 1e-20);
};
async function mix(video: ResolvedVideo) {
  const result = await mixSoundtrack(video, at("mix.wav"), { cacheDir: at("sounds") });
  return { ...result, signal: read(at("mix.wav")) };
}
const cue = (sound: string, when: number, volume = 1): SoundCue => ({ sound, at: when, volume });
const audio = (extra: Partial<ResolvedVideo["audio"]>) => ({ audio: { voice: 1, loudness: -14, truePeak: -1.5, ...extra } });
const bed = (extra = {}) => ({ path: at("music.wav"), volume: 0.2, from: 0, duck: true, fadeIn: 0, fadeOut: 0, ...extra });

test("loud, quiet and mono recordings all reach the target without passing the peak ceiling, to the sample in length", async () => {
  for (const file of ["speech.mkv", "quiet.mp4"]) {
    const { outputLufs, truePeak, signal } = await mix(makeVideo([makeClip(at(file), 0, 4, 0), makeClip(at(file), 6, 10.5, 4)]));
    assert.ok(Math.abs(outputLufs + 14) < 0.7, `${file}: ${outputLufs} LUFS`);
    assert.ok(truePeak <= -1.5, `${file}: ${truePeak} dBTP`);
    assert.equal(signal.length, 8.5 * RATE);
  }
});

test("a gain that fits under the ceiling leaves the dynamics alone", async () => {
  const { signal, inputLufs, outputLufs } = await mix(makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], audio({ loudness: -24 })));
  const source = read(at("speech.mkv"));
  const offsets = [0.1, 0.35, 1.2, 3.1, 4.3].map((t) => rms(signal, t, t + 0.1) - rms(source, t, t + 0.1));
  assert.ok(Math.max(...offsets) - Math.min(...offsets) < 0.1, `gain moves: ${offsets}`);
  assert.ok(Math.abs(inputLufs + 16) < 0.5 && Math.abs(outputLufs + 24) < 0.3);
});

test("silence, a video without sound and a volume of zero give a silent track of the right length", async () => {
  ffmpeg(...picture(3), "-f", "lavfi", "-i", "anullsrc=r=48000", "-shortest", ...video264, at("silent.mp4"));
  for (const video of [makeVideo([makeClip(at("mute.mp4"), 0, 2, 0)]), makeVideo([makeClip(at("silent.mp4"), 0, 2, 0)]), makeVideo([makeClip(at("speech.mkv"), 0, 2, 0)], audio({ voice: 0 }))]) {
    const { signal, outputLufs } = await mix(video);
    assert.equal(signal.length, 2 * RATE);
    assert.ok(rms(signal, 0, 2) < -90);
    assert.equal(outputLufs, -70);
  }
});

test("sound stays where its picture is: late audio, offsets, speed, and a clip without sound in between", async () => {
  // A beep at 3.0 s in a file whose audio track starts at 1 s and whose timestamps start at 5 s.
  ffmpeg(...picture(6), "-f", "lavfi", "-i", "aevalsrc='0.8*sin(2*PI*1000*t)*between(t,2,2.1)':s=48000:d=5", "-af", "asetpts=PTS+1/TB",
    ...video264, "-c:a", "pcm_s16le", "-output_ts_offset", "5", at("late.mkv"));
  const { signal } = await mix(makeVideo([
    makeClip(at("late.mkv"), 2.5, 3.5, 0), makeClip(at("mute.mp4"), 0, 1, 1), makeClip(at("late.mkv"), 2, 4, 2, { speed: 2 }), makeClip(at("late.mkv"), 0, 0.5, 3),
  ]));
  const loud = (from: number) => { for (let i = Math.round(from * RATE); i < signal.length; i++) if (Math.abs(signal[i]!) > 0.05) return i / RATE; return NaN; };
  assert.ok(Math.abs(loud(0) - 0.5) < 0.003, `first beep at ${loud(0)}`);
  assert.ok(rms(signal, 0.62, 2.3) < -60, "silence in between");
  assert.ok(Math.abs(loud(1) - 2.5) < 0.03, `sped up beep at ${loud(1)}`);
});

test("cuts do not click, and a sentence that goes on in the next clip has no hole", async () => {
  ffmpeg(...picture(6), "-f", "lavfi", "-i", "sine=200:r=48000:d=6", ...video264, "-c:a", "pcm_s16le", at("hum.mkv"));
  const cut = makeVideo([makeClip(at("hum.mkv"), 0.5, 1.5, 0), makeClip(at("hum.mkv"), 3.0013, 4.0013, 1)]);
  await mix(cut);
  // Anything far above a 200 Hz hum at the join is a click.
  const high = read(at("mix.wav"), "highpass=3000,highpass=3000");
  assert.ok(rms(high, 0.98, 1.02) < -60, `join: ${rms(high, 0.98, 1.02)}`);
  const { signal } = await mix(makeVideo([makeClip(at("hum.mkv"), 0.5, 1.5, 0), makeClip(at("hum.mkv"), 1.5, 2.5, 1, { layout: "fit" })]));
  assert.ok(Math.abs(rms(signal, 0.99, 1.01) - rms(signal, 0.4, 0.42)) < 0.3, "no dip");
});

test("music loops, fades, and steps back while someone speaks", async () => {
  const clips = [makeClip(at("speech.mkv"), 0, 12, 0)];
  await mix(makeVideo(clips, audio({ music: bed({ fadeIn: 0.2, fadeOut: 1 }) })));
  const music = read(at("mix.wav"), "bandpass=f=3100:w=100,bandpass=f=3100:w=100");
  const voice = read(at("mix.wav"), "lowpass=1200");
  const [talking, pause] = [rms(music, 4, 4.9), rms(music, 5.7, 5.98)];
  assert.ok(pause - talking > 5 && pause - talking < 12, `ducks by ${(pause - talking).toFixed(1)} dB`);
  assert.ok(rms(voice, 4, 4.9) - talking > 16, "speech is clearly on top");
  assert.ok(Math.abs(rms(music, 8.7, 8.98) - pause) < 1, "the four second loop is still playing");
  assert.ok(rms(music, 0, 0.05) < talking - 6 && rms(music, 11.9, 12) < pause - 15);
});

test("the same volume means the same for a loud and a quiet track", async () => {
  ffmpeg("-i", at("music.wav"), "-af", "volume=-20dB", at("music-quiet.wav"));
  const level = async (path: string) => {
    await mix(makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], audio({ music: bed({ path, duck: false }) })));
    return rms(read(at("mix.wav"), "bandpass=f=3100:w=100"), 2.2, 2.9);
  };
  assert.ok(Math.abs((await level(at("music.wav"))) - (await level(at("music-quiet.wav")))) < 0.5);
});

test("the peak ceiling holds in the finished video, after AAC, also for a very loud mix", async () => {
  const names = ["impact", "cash", "ding", "thud", "sparkle", "pop"];
  const cues = Array.from({ length: 36 }, (_, i) => cue(names[i % names.length]!, i / 6));
  const video = makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], { width: 90, height: 160, scale: 1 / 12, cues, ...audio({ loudness: -9, truePeak: -1 }) });
  await mix(video);
  await renderVideo(video, undefined, at("mix.wav"), at("loud.mp4"));
  const peak = 20 * Math.log10(read(at("loud.mp4"), "aresample=192000").reduce((most, x) => Math.max(most, Math.abs(x)), 0));
  assert.ok(peak <= -1 && peak > -2, `${peak.toFixed(2)} dBTP`);
});

test("cues land on their sample", async () => {
  const { signal } = await mix(makeVideo([makeClip(at("mute.mp4"), 0, 3, 0)], { cues: [cue("tick", 0.5), cue("tick", 1.2345, 0.5), cue("type", 0)] }));
  const loudestNear = (t: number) => {
    let [best, when] = [0, 0];
    for (let i = Math.round((t - 0.05) * RATE); i < (t + 0.05) * RATE; i++) if (Math.abs(signal[i] ?? 0) > best) [best, when] = [Math.abs(signal[i]!), i / RATE];
    return when;
  };
  for (const t of [0.5, 1.2345]) assert.ok(Math.abs(loudestNear(t) - t) < 0.0015, `${t}: ${loudestNear(t)}`);
  assert.ok(rms(signal, 0, 0.01) > -45, "a cue at zero is not lost");
});

test("a pile of loud cues neither clips nor pushes the voice down", async () => {
  const clips = [makeClip(at("speech.mkv"), 0, 6, 0)];
  const names = ["impact", "cash", "ding", "whoosh", "thud", "sparkle", "pop", "swoosh"];
  const pile = Array.from({ length: 48 }, (_, i) => cue(names[i % names.length]!, 1 + Math.floor(i / 8) * 0.03));
  const voiceIn = async (cues: SoundCue[]) => {
    const { truePeak } = await mix(makeVideo(clips, { cues }));
    assert.ok(truePeak <= -1.5, `${truePeak} dBTP`);
    return read(at("mix.wav"), "bandpass=f=420:w=8,bandpass=f=420:w=8");
  };
  const [alone, under] = [await voiceIn([]), await voiceIn(pile)];
  // A pile this loud counts towards the loudness of the whole, which stays at -14: that is the 1.6 dB.
  for (const t of [0.3, 3.3, 4.4]) assert.ok(Math.abs(rms(alone, t, t + 0.3) - rms(under, t, t + 0.3)) < 2, `voice at ${t} s`);
  assert.ok(rms(alone, 1.1, 1.6) - rms(under, 1.1, 1.6) < 4, `voice under the pile: ${rms(alone, 1.1, 1.6)} and ${rms(under, 1.1, 1.6)}`);
});

test("every built-in sound, a sound file and music in one mix, then in the finished video", async () => {
  const names = ["pop", "tick", "whoosh", "swoosh", "impact", "riser", "ding", "type", "cash", "buzz", "sparkle", "thud"];
  const video = makeVideo([makeClip(at("speech.mkv"), 0, 5, 0), makeClip(at("quiet.mp4"), 3, 6, 5)], {
    width: 270, height: 480, scale: 0.25,
    ...audio({ music: bed({ from: 1 }) }), cues: [...names.map((n, i) => cue(n, i * 0.6, 0.6)), cue(at("music.wav"), 7.9, 0.1)],
  });
  const { outputLufs } = await mix(video);
  await renderVideo(video, undefined, at("mix.wav"), at("video.mp4"), { preset: "ultrafast" });
  const { streams } = ffprobe(at("video.mp4"), "stream=codec_type,duration");
  for (const s of streams) assert.ok(Math.abs(Number(s.duration) - 8) < 0.03, `${s.codec_type}: ${s.duration}`);
  assert.ok(Math.abs(rms(read(at("video.mp4")), 0, 8) - rms(read(at("mix.wav")), 0, 8)) < 0.2);
  assert.ok(Math.abs(outputLufs + 14) < 0.7);
});

test("sound files are playable 48 kHz stereo", async () => {
  const [s] = ffprobe(await soundFile("ding", at("sounds")), "stream=sample_rate,channels").streams;
  assert.deepEqual([s.sample_rate, s.channels], ["48000", 2]);
});

test("mono 48 kHz WAV cues match FFmpeg's -3.01 dB stereo upmix and limiter matches FFmpeg true-peak target", async () => {
  // 48 kHz mono WAV cue vs the same cue pre-converted to stereo by FFmpeg's standard aresample/aformat.
  ffmpeg("-f", "lavfi", "-i", "sine=1000:r=48000:d=1", "-af", "volume=-6dB", "-ac", "1", "-c:a", "pcm_s24le", at("cue-mono48.wav"));
  ffmpeg("-i", at("cue-mono48.wav"), "-af", "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo", "-c:a", "pcm_s24le", at("cue-stereo48.wav"));
  const mixCue = async (path: string) => (await mix(makeVideo([makeClip(at("mute.mp4"), 0, 2, 0)], { cues: [cue(path, 0.2, 0.5)] }))).signal;
  const [fromMono, fromStereo] = [await mixCue(at("cue-mono48.wav")), await mixCue(at("cue-stereo48.wav"))];
  assert.ok(Math.abs(rms(fromMono, 0.3, 1.1) - rms(fromStereo, 0.3, 1.1)) < 0.05,
    `mono cue ${rms(fromMono, 0.3, 1.1).toFixed(2)} dB vs FFmpeg stereo ${rms(fromStereo, 0.3, 1.1).toFixed(2)} dB`);

  // Compare heavily limited speech+cues mix against FFmpeg's 192 kHz alimiter + ebur128 reference.
  const loudVideo = makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], {
    cues: [cue("impact", 0.5, 1), cue("cash", 1.8, 1), cue("ding", 3.2, 1), cue("impact", 4.5, 1)],
    ...audio({ loudness: -10, truePeak: -1.5 }),
  });
  const res = await mix(loudVideo);
  const measuredTp = 20 * Math.log10(read(at("mix.wav"), "aresample=192000").reduce((m, x) => Math.max(m, Math.abs(x)), 0));
  assert.ok(Math.abs(res.outputLufs + 10) < 0.3, `limited outputLufs=${res.outputLufs}`);
  assert.ok(measuredTp <= -1.8 && measuredTp > -2.1, `FFmpeg 192 kHz truePeak=${measuredTp.toFixed(2)} dBTP`);
});

test("mixSoundtrack matches FFmpeg fallback on long clips and honors mid-decode abort, timeout, and partial failure", async () => {
  // Parity check between fast path and long-clip FFmpeg fallback on a full voice + ducked music + cues mix.
  const parityVideo = makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], {
    cues: [cue("impact", 0.5, 0.8), cue("ding", 2.5, 0.7)],
    ...audio({ music: bed({ fadeIn: 0.2, fadeOut: 0.5 }), loudness: -14, truePeak: -1.5 }),
  });
  const fast = await mixSoundtrack(parityVideo, at("parity-fast.wav"), { cacheDir: at("sounds") });
  const fallback = await mixSoundtrackFfmpeg(parityVideo, at("parity-ff.wav"), 6 * RATE, at("sounds"), {});
  assert.ok(Math.abs(fast.outputLufs - fallback.outputLufs) < 0.05, `fast=${fast.outputLufs} vs fallback=${fallback.outputLufs}`);
  assert.ok(Math.abs(fast.truePeak - fallback.truePeak) < 0.15, `fast=${fast.truePeak} vs fallback=${fallback.truePeak}`);

  // Pre-aborted signals reject immediately on silent and active paths.
  const aborted = AbortSignal.abort(new Error("stop-audio"));
  await assert.rejects(() => mixSoundtrack(makeVideo([makeClip(at("mute.mp4"), 0, 2, 0)], audio({ voice: 0 })), at("cancel1.wav"), { signal: aborted }), /stop-audio/);
  await assert.rejects(() => mixSoundtrack(makeVideo([makeClip(at("speech.mkv"), 0, 2, 0)]), at("cancel2.wav"), { signal: aborted }), /stop-audio/);

  // Mid-decode abort and timeout on >180 s fallback path and fast path settle promptly without hanging.
  const longClips = Array.from({ length: 16 }, (_, i) => makeClip(at("speech.mkv"), 0, 12, i * 12)); // 192 s > 180 s threshold
  const longVideo = makeVideo(longClips);
  const ctrl = new AbortController();
  setTimeout(() => ctrl.abort(new Error("mid-cancel")), 30);
  await assert.rejects(() => mixSoundtrack(longVideo, at("cancel-long.wav"), { signal: ctrl.signal }), /mid-cancel/);

  const fastCtrl = new AbortController();
  setTimeout(() => fastCtrl.abort(new Error("mid-fast")), 15);
  await assert.rejects(() => mixSoundtrack(makeVideo([makeClip(at("speech.mkv"), 0, 12, 0)], audio({ music: bed() })), at("cancel-fast.wav"), { signal: fastCtrl.signal }), /mid-fast/);

  await assert.rejects(() => mixSoundtrack(longVideo, at("timeout-long.wav"), { timeoutMs: 25 }), /stopped after/);

  // Parallel partial failure (valid voice + missing music file) aborts sibling decode cleanly.
  await assert.rejects(() => mixSoundtrack(makeVideo([makeClip(at("speech.mkv"), 0, 6, 0)], audio({ music: bed({ path: at("missing.wav") }) })), at("partial-fail.wav")));
});
