import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { FocusKey, ResolvedClip, ResolvedVideo } from "../../src/types.ts";

export function scratchDir(name: string): { path: (file: string) => string; remove: () => void } {
  const dir = mkdtempSync(join(tmpdir(), `fleece-${name}-`));
  return { path: (file) => join(dir, file), remove: () => rmSync(dir, { recursive: true, force: true }) };
}

export const ffmpeg = (...args: string[]): Buffer =>
  execFileSync("ffmpeg", ["-nostdin", "-hide_banner", "-v", "error", "-y", ...args], { maxBuffer: 1 << 30 });

export const ffprobe = (path: string, entries: string): Record<string, any> =>
  JSON.parse(execFileSync("ffprobe", ["-v", "error", "-of", "json", "-count_frames", "-show_entries", entries, path]).toString());

const BITS = 10;
/** The frame number in binary, as ten black or white columns. Survives cropping top and bottom, scaling and compression. */
export const counter = Array.from({ length: BITS }, (_, i) =>
  `drawbox=x=iw*${i}/${BITS}:y=0:w=iw/${BITS}:h=ih:t=fill:color=white:enable='bitand(n,${2 ** i})'`).join(",");

/** Reads the counter back from a video whose frame shows the whole width of the source. */
export function readCounter(path: string, crop = "crop=iw:ih/8"): number[] {
  const raw = ffmpeg("-i", path, "-vf", `${crop},scale=${BITS * 8}:8:flags=area,format=gray`, "-f", "rawvideo", "-");
  const size = BITS * 8 * 8;
  return Array.from({ length: raw.length / size }, (_, f) => {
    let n = 0;
    for (let i = 0; i < BITS; i++) if (raw[f * size + 4 * BITS * 8 + i * 8 + 4]! > 128) n += 2 ** i;
    return n;
  });
}

/** Pixels of one frame as RGB, converted the way a BT.709 player would. */
export function rgbFrame(path: string, frame: number): Buffer {
  return ffmpeg("-i", path, "-vf", `select=eq(n\\,${frame}),scale=in_color_matrix=bt709:flags=accurate_rnd+full_chroma_int`, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-");
}

export const centre: FocusKey[] = [{ t: 0, x: 0.5, y: 0.5 }];

export function makeClip(path: string, from: number, to: number, start: number, extra: Partial<ResolvedClip> = {}): ResolvedClip {
  const speed = extra.speed ?? 1;
  const at = [{ t: start, x: 0.5, y: 0.5 }];
  return { source: "main", path, from, to, speed, start, end: start + (to - from) / speed, layout: "fill", focus: at, focus2: at, volume: 1, ...extra };
}

export function makeVideo(clips: ResolvedClip[], extra: Partial<ResolvedVideo> = {}): ResolvedVideo {
  const fps = extra.fps ?? 30;
  const duration = clips.at(-1)!.end;
  const width = extra.width ?? 1080;
  return {
    width, height: 1920, scale: width / 1080, fps, frames: Math.round(duration * fps), duration,
    theme: { name: "test", fonts: { display: "Inter", body: "Inter" }, colors: { accent: "#fff", accent2: "#fff", text: "#fff", ink: "#000", surface: "#000", good: "#0f0", bad: "#f00" }, radius: 0, stroke: 0, uppercase: false, motion: 1 },
    clips, media: [], punches: [], layers: [], words: [], cues: [],
    audio: { voice: 1, loudness: -14, truePeak: -1.5 },
    ...extra,
  };
}
