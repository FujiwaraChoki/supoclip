import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { withScratch } from "../cleanup.ts";
import { fileUrl, runFfmpeg } from "../media/ffmpeg.ts";
import { probeDetails } from "../media/probe.ts";
import type { ProbeInfo, ResolvedClip, ResolvedVideo, SoundCue } from "../types.ts";
import { soundFile } from "./sounds.ts";

export interface MixOptions {
  /** Where built-in sounds are kept between renders. Default: made for this mix and thrown away. */
  cacheDir?: string;
  /** Already-probed media metadata, avoiding redundant ffprobe spawns. */
  details?: Record<string, ProbeInfo>;
  signal?: AbortSignal;
  timeoutMs?: number;
}

const RATE = 48_000;
/** Speech and music are both brought to this loudness (LUFS) first, so a volume means the same for every recording. */
const WORKING_LEVEL = -16;
/** Below this a "voice" is room noise, and turning it up would only make hiss. */
const SILENCE = -50;
const FADE = 0.01;
const FORMAT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo";
const STEM = ["-c:a", "pcm_f32le", "-f", "wav"];

interface Loudness { lufs: number; truePeak: number }

/** Voice, music and sound cues to one 48 kHz stereo WAV, exactly as long as the video, at the target loudness. */
export async function mixSoundtrack(video: ResolvedVideo, out: string, options: MixOptions = {}): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }> {
  const run = { signal: options.signal, timeoutMs: options.timeoutMs };
  const known = new Map<string, Promise<ProbeInfo>>();
  const detailsOf: ProbeLookup = (path) => {
    const preprobed = options.details?.[path];
    if (preprobed) return Promise.resolve(preprobed);
    let info = known.get(path);
    if (!info) known.set(path, (info = probeDetails(path)));
    return info;
  };
  const length = Math.round((video.frames / video.fps) * RATE);
  const { loudness: target, truePeak: ceiling } = video.audio;
  return withScratch("mix", async (scratch) => {
    await mkdir(dirname(out), { recursive: true });
    const [voice, bed] = [join(scratch, "voice.wav"), join(scratch, "mix.wav")];
    const [voiceLufs, musicLufs] = await Promise.all([voiceStem(video, voice, detailsOf, run), measureMusic(video, run)]);
    const mix = await mixStems(video, voice, voiceLufs, musicLufs, length, options.cacheDir ?? scratch, bed, detailsOf, run);

    // Peaks up to 9 dB over the ceiling are caught by the limiter, which nobody hears on speech. A few lone effects are not
    // speech: those only get as loud as their own peaks allow.
    const continuous = voiceLufs > SILENCE || musicLufs > SILENCE;
    const headroom = ceiling - mix.truePeak;
    let gain = Number.isFinite(mix.lufs) ? Math.min(target - mix.lufs, headroom + (continuous ? 9 : 0)) : Math.min(0, headroom);
    let result = await master(bed, gain, ceiling, length, out, run);
    // Limiting takes a little loudness away; give it back once.
    const missing = Math.min(target - result.lufs, 2);
    if (missing > 0.3 && gain > headroom && continuous) result = await master(bed, (gain += missing), ceiling, length, out, run);
    return { inputLufs: floor(mix.lufs), outputLufs: floor(result.lufs), truePeak: floor(result.truePeak) };
  });
}

/** Silence is minus infinity inside. -70 LUFS is where the standard stops counting. */
const floor = (value: number): number => Math.max(-70, value);

type RunOptions = { signal?: AbortSignal; timeoutMs?: number };
type ProbeLookup = (path: string) => Promise<ProbeInfo>;

/** The footage's own sound, clip after clip. Written with the clips' volumes, measured without them. */
async function voiceStem(video: ResolvedVideo, out: string, detailsOf: ProbeLookup, run: RunOptions): Promise<number> {
  const details = new Map(await Promise.all([...new Set(video.clips.map((c) => c.path))].map(async (path) => [path, await detailsOf(path)] as const)));
  const inputs: string[] = [];
  const chains: string[] = [];
  const takes = joinContinuous(video.clips, 0.5 / video.fps);
  takes.forEach((take, i) => {
    const samples = Math.round(take.end * RATE) - Math.round(take.start * RATE);
    const seconds = samples / RATE;
    // The decoder needs a moment before the cut, or the first milliseconds are missing.
    const early = Math.min(take.from, 0.1);
    let source = `anullsrc=r=${RATE}:cl=stereo`;
    if (details.get(take.path)!.hasAudio) {
      inputs.push("-ss", (take.from - early).toFixed(6), "-t", (seconds * take.speed + early + 0.5).toFixed(6), "-i", fileUrl(take.path));
      // async=1 and first_pts fill holes in the timestamps with silence, so sound stays with its picture.
      source = `[${inputs.filter((a) => a === "-i").length - 1}:a:0]aresample=${RATE}:async=1:first_pts=0,${FORMAT},atrim=start=${early.toFixed(6)},asetpts=PTS-STARTPTS${tempo(take.speed)}`;
    }
    const fade = Math.min(FADE, seconds / 4);
    chains.push(`${source},apad,atrim=end_sample=${samples},afade=t=in:d=${fade},afade=t=out:st=${seconds - fade}:d=${fade},asplit[r${i}][t${i}]`, `[t${i}]volume=${take.volume}[v${i}]`);
  });
  const all = (name: string) => takes.map((_, i) => `[${name}${i}]`).join("") + `concat=n=${takes.length}:v=0:a=1`;
  return (await measured([...inputs, "-filter_complex", [...chains, `${all("v")}[voice]`, `${all("r")},${LOUDNESS_METER}[meter]`].join(";"), "-map", "[voice]", ...STEM, fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run)).lufs;
}

interface Take { path: string; from: number; speed: number; volume: number; start: number; end: number }

/** Clips that carry on where the last one ended (a new layout in mid-sentence) are one take: a fade there would be a hole in a word. */
export function joinContinuous(clips: ResolvedClip[], tolerance: number): Take[] {
  const takes: Take[] = [];
  for (const { path, from, speed, volume, start, end } of clips) {
    const last = takes.at(-1);
    const continues = last && last.path === path && last.speed === speed && last.volume === volume
      && Math.abs(last.from + (start - last.start) * speed - from) <= tolerance;
    if (continues) last.end = end;
    else takes.push({ path, from, speed, volume, start, end });
  }
  return takes;
}

/** Changes speed, not pitch. One atempo beyond 2x skips samples instead of blending them, so bigger changes are chained. */
export function tempo(speed: number): string {
  let [rest, filters] = [speed, ""];
  for (; rest > 2; rest /= 2) filters += ",atempo=2";
  for (; rest < 0.5; rest *= 2) filters += ",atempo=0.5";
  return rest === 1 ? filters : `${filters},atempo=${rest}`;
}

async function measureMusic(video: ResolvedVideo, run: RunOptions): Promise<number> {
  const { music } = video.audio;
  if (!music) return -Infinity;
  return (await measured(["-ss", music.from.toFixed(6), "-t", String(video.duration), "-i", fileUrl(music.path), "-map", "0:a:0", "-af", LOUDNESS_METER, "-f", "null", "-"], run)).lufs;
}

async function mixStems(video: ResolvedVideo, voicePath: string, voiceLufs: number, musicLufs: number, length: number, cacheDir: string, out: string, detailsOf: ProbeLookup, run: RunOptions): Promise<Loudness> {
  const { music, voice: voiceVolume } = video.audio;
  const seconds = length / RATE;
  const exact = `apad,atrim=end_sample=${length}`;
  const inputs = ["-i", fileUrl(voicePath)];
  let count = 1;
  const chains = [`[0:a]${FORMAT},volume=${toWorkingLevel(voiceLufs)}dB,volume=${voiceVolume},${exact}${music?.duck ? ",asplit[voice][key]" : "[voice]"}`];
  const buses = ["[voice]"];

  if (music) {
    inputs.push("-ss", music.from.toFixed(6), "-i", fileUrl(music.path));
    const { duration } = await detailsOf(music.path);
    const loop = Math.max(0.1, duration - music.from);
    const fades = [
      music.fadeIn > 0 ? `,afade=t=in:d=${music.fadeIn}` : "",
      music.fadeOut > 0 ? `,afade=t=out:st=${Math.max(0, seconds - music.fadeOut)}:d=${music.fadeOut}` : "",
    ].join("");
    // The loop point gets the same tiny fades as a cut.
    const repeat = loop < seconds
      ? `atrim=end=${loop},afade=t=in:d=${FADE},afade=t=out:st=${loop - FADE}:d=${FADE},aloop=loop=-1:size=${Math.round(loop * RATE)},asetpts=N/SR/TB,`
      : "";
    chains.push(`[${count++}:a:0]aresample=${RATE},${FORMAT},${repeat}${exact},volume=${toWorkingLevel(musicLufs)}dB,volume=${music.volume}${fades}[music]`);
    if (music.duck) {
      // About 9 dB down while someone speaks, back within half a second.
      // sidechaincompress can stop when one input ends while the other still has samples
      // queued. Matching block sizes keep both inputs in step through the end of the music.
      const blocks = "asetnsamples=n=1024:p=0";
      chains.push(
        `[music]${blocks}[bed]`,
        `[key]${blocks}[control]`,
        "[bed][control]sidechaincompress=threshold=0.04:ratio=4:knee=4:attack=20:release=400:detection=rms[ducked]",
      );
      buses.push("[ducked]");
    } else buses.push("[music]");
  }

  const cues = distinctCues(video.cues, seconds);
  if (cues.length) {
    const labels: string[] = [];
    for (const [sound, same] of Map.groupBy(cues, (cue) => cue.sound)) {
      inputs.push("-i", fileUrl(await soundFile(sound, cacheDir)));
      const input = count++;
      const copies = same.map((_, i) => `[s${input}_${i}]`);
      chains.push(`[${input}:a:0]aresample=${RATE},${FORMAT},asplit=${same.length}${copies.join("")}`);
      same.forEach((cue, i) => {
        const label = `[q${input}_${i}]`;
        chains.push(`${copies[i]}volume=${cue.volume},adelay=delays=${Math.round(Math.max(0, cue.at) * RATE)}S:all=1${label}`);
        labels.push(label);
      });
    }
    // A limiter of their own: when many effects land together they hold each other back, not the voice.
    chains.push(`${labels.join("")}amix=inputs=${labels.length}:normalize=0:duration=longest,alimiter=limit=0.6:attack=2:release=80:level=0:latency=1,${exact}[cues]`);
    buses.push("[cues]");
  }

  chains.push(`${buses.join("")}amix=inputs=${buses.length}:normalize=0:duration=longest,${exact},asplit[mix][m]`, `[m]${METER}[meter]`);
  return measured([...inputs, "-filter_complex", chains.join(";"), "-map", "[mix]", ...STEM, fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run);
}

const toWorkingLevel = (lufs: number): number => (lufs > SILENCE ? Math.max(-30, Math.min(30, WORKING_LEVEL - lufs)) : 0);

/** The same sound twice at the same moment is only louder and hollow: the loudest one stays. */
export function distinctCues(cues: SoundCue[], seconds: number): SoundCue[] {
  const kept: SoundCue[] = [];
  for (const cue of cues.filter((c) => c.at < seconds && c.volume > 0).sort((a, b) => a.at - b.at || b.volume - a.volume)) {
    const twin = kept.findLast((k) => k.sound === cue.sound);
    if (twin && cue.at - twin.at < 0.015) twin.volume = Math.max(twin.volume, cue.volume);
    else kept.push({ ...cue });
  }
  return kept;
}

/** AAC does not keep the wave exactly: peaks in the finished video come out up to 0.25 dB higher than in the mix. */
const FOR_AAC = 0.4;

/**
 * One constant gain, then a true-peak limiter (at 192 kHz, so peaks between samples count). loudnorm would switch to its
 * dynamic mode as soon as a peak is in the way and make the music breathe.
 */
function master(input: string, gain: number, ceiling: number, length: number, out: string, run: RunOptions): Promise<Loudness> {
  const limit = 10 ** ((ceiling - FOR_AAC) / 20);
  const chain = `[0:a]volume=${gain.toFixed(3)}dB,aresample=192000,alimiter=limit=${limit.toFixed(5)}:attack=5:release=60:level=0:latency=1,aresample=${RATE},apad,atrim=end_sample=${length},asplit[out][m];[m]${METER}[meter]`;
  return measured(["-i", fileUrl(input), "-filter_complex", chain, "-map", "[out]", "-c:a", "pcm_s24le", "-f", "wav", fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run);
}

/**
 * loudnorm can measure too, but reads a short, busy mix half a dB too low. The summary rounds loudness to 0.1, so the
 * running value is printed as well; the last one counts.
 */
export const METER = "ebur128=peak=true:metadata=1:framelog=quiet,ametadata=print:key=lavfi.r128.I";
/** Loudness only (no 4x oversampled true-peak filter) for stems whose peak is not used. */
export const LOUDNESS_METER = "ebur128=peak=none:metadata=1:framelog=quiet,ametadata=print:key=lavfi.r128.I";

async function measured(args: string[], run: RunOptions): Promise<Loudness> {
  const { stderr } = await runFfmpeg(args, { ...run, loglevel: "info" });
  const lufs = Number(/^.*lavfi\.r128\.I=(\S+)/s.exec(stderr)?.[1]);
  const peak = / Peak: +(\S+) dBFS/.exec(stderr)?.[1];
  // -70 is as low as the meter goes: silence.
  return { lufs: lufs > -70 ? lufs : -Infinity, truePeak: peak === undefined || peak === "-inf" ? -Infinity : Number(peak) };
}
