import { statSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { detectShots } from "../analyze/index.ts";
import { mixSoundtrack } from "../audio/index.ts";
import { captureOverlay, openBrowser, type Browser } from "../capture/index.ts";
import { withScratch } from "../cleanup.ts";
import { type Extras, looks, planVideo, reviewVideo, timelineOf, type PlanResult, type ReviewResult } from "../director/index.ts";
import { FleeceError, hasErrors, type Problem } from "../errors.ts";
import { contactSheet, ffmpegVersion, renderVideo, type OutputLogo, type Preset } from "../media/index.ts";
import type { MediaDetails } from "../media/probe.ts";
import { engineVersion } from "../package.ts";
import { fileProblem } from "../project/paths.ts";
import type { Model, ProbeInfo, Project, ResolvedVideo } from "../types.ts";
import { drawFrames, drawSheets, pickMoments, type Moment } from "./pictures.ts";
import { prepare, type Input, type PrepareContext, type Prepared } from "./prepare.ts";

export interface FleeceOptions {
  /** Chrome processes that may draw at the same time, over all jobs. Default: half the processor threads, at most 4. */
  concurrency?: number;
  /** FFmpeg thread budget, shared up to 1080p with the default preset. Default 4 or as many as there are. */
  threads?: number;
  /** Where the built-in sounds are kept between renders. Default: ~/.cache/fleece. */
  cacheDir?: string;
  /** Path of a chrome-headless-shell. Default: FLEECE_CHROME, or the newest one that is installed. */
  chrome?: string;
  /** Only files inside these folders may be used. Set it whenever a project comes from someone else. */
  mediaRoots?: string[];
  /** Seconds a finished video may have. Default 900. Memory and temporary files grow with it. */
  maxDuration?: number;
  /** The template library. Default: the one that comes with Fleece. */
  templatesDir?: string;
}

export interface JobOptions {
  signal?: AbortSignal;
  /** Any error stops the job. Otherwise scenes with errors are left out and reported. */
  strict?: boolean;
}

export interface CheckOptions extends JobOptions {
  /** Look at every scene in Chrome for text that is cut off or covered. Default true; false takes milliseconds. */
  layout?: boolean;
}

export interface Report {
  /** Seconds and frames of the finished video. */
  duration: number;
  frames: number;
  problems: Problem[];
  /** Ids of scenes, b-roll and caption groups that are not in the video because they had errors. */
  dropped: string[];
}

export interface CheckResult extends Report { /** False when there is any error. */ ok: boolean }

export interface PreviewOptions extends JobOptions {
  /** Seconds to show. Default: every scene when it is complete, and moments in between. */
  at?: number[];
  /** Also keep the frames in full size in this folder. */
  framesDir?: string;
}

export interface PreviewResult extends Report { out: string; moments: Moment[] }

export interface Progress { stage: "prepare" | "draw" | "encode"; /** Of the whole job, 0 to 1. */ progress: number }

export interface RenderJobOptions extends JobOptions {
  /** Draw this PNG above every other layer in the final export. */
  logo?: OutputLogo;
  onProgress?: (progress: Progress) => void;
  /** x264 quality (default 17, lower is better) and preset. The default is made for speed: see renderVideo. */
  crf?: number;
  preset?: Preset;
  /** Limit for drawing and for encoding, each. Default 10 minutes. */
  timeoutMs?: number;
}

export interface RenderResult extends Report {
  out: string;
  /** Milliseconds. The overlay and the soundtrack are made at the same time. */
  timings: { prepare: number; overlay: number; soundtrack: number; encode: number; total: number };
  loudness: { input: number; output: number; truePeak: number };
  /** Everything the result depends on besides the project. Chrome is missing when nothing was drawn. */
  versions: { engine: string; chrome?: string; ffmpeg: string; templates: Record<string, string> };
}

export interface PlanOptions { signal?: AbortSignal; /** What the video is about, and anything the transcript cannot tell. */ context?: string; /** For example "calm and factual". */ style?: string; /** The opening, if it is already written: it is shown word for word. "" is a video without one. Left out, the model writes it. */ headline?: string; /** What else to ask for: photos to look for, emojis in the captions, sounds on words. */ extras?: Extras; /** Pictures of other moments of the same recording. Those that show what is talked about are named in `pictures[].moments`. */ recording?: string[] }
export interface ReviewOptions { signal?: AbortSignal; context?: string }

export interface Fleece {
  /** Finds problems without making anything. */
  check(input: Input, options?: CheckOptions): Promise<CheckResult>;
  /** One contact sheet of finished frames. */
  preview(input: Input, out: string, options?: PreviewOptions): Promise<PreviewResult>;
  /** Finished frames in full size, as JPEG files in `dir`, one per entry of `seconds`. */
  frames(input: Input, seconds: number[], dir: string, options?: JobOptions): Promise<string[]>;
  render(input: Input, out: string, options?: RenderJobOptions): Promise<RenderResult>;
  /** Has a model choose the scenes. The scenes the project already has are replaced. Where every clip has the layout "fit", nothing is asked about the crop. */
  plan(input: Input, model: Model, options?: PlanOptions): Promise<PlanResult>;
  /** Has a model look at the finished frames and list what a viewer would mind. */
  review(input: Input, model: Model, options?: ReviewOptions): Promise<ReviewResult>;
  /** Stops the browsers. Jobs that are still running fail. */
  close(): Promise<void>;
}

/** Share of the work that is done when a stage ends. */
const PREPARED = 0.08, DRAWN = 0.5;

/** An engine that keeps its browsers warm between jobs. Chrome starts with the first job that needs it. */
export async function createFleece(options: FleeceOptions = {}): Promise<Fleece> {
  const { concurrency, threads, chrome, mediaRoots, maxDuration, templatesDir } = options;
  const cacheDir = options.cacheDir ?? join(process.env.XDG_CACHE_HOME || join(homedir(), ".cache"), "fleece");
  let opened: Promise<Browser> | undefined;
  let closed = false;

  const browser = (): Promise<Browser> => {
    if (closed) throw new Error("This Fleece engine is closed. Create a new one with createFleece().");
    return (opened ??= openBrowser({ concurrency, chrome }).catch((error: unknown) => {
      opened = undefined; // the next job may have more luck
      throw error;
    }));
  };
  const ready = (input: Input, job: JobOptions, layout = true): Promise<Prepared> => {
    const context: PrepareContext = { templatesDir, mediaRoots, maxDuration, strict: job.strict, signal: job.signal };
    return prepare(input, layout ? { ...context, browser } : context);
  };
  const draw = async (video: ResolvedVideo, signal?: AbortSignal, details?: Record<string, MediaDetails>) => ({
    signal, ...(details ? { details } : {}), ...(video.layers.length > 0 ? { browser: await browser() } : {}),
  });
  const report = ({ video, problems, dropped }: Prepared): Report => ({ duration: video.duration, frames: video.frames, problems, dropped });

  /** Pictures for a model to look at, which are gone when it has answered. */
  const withSheets = <T>(video: ResolvedVideo, moments: Moment[], signal: AbortSignal | undefined, details: Record<string, MediaDetails>, use: (sheets: string[]) => Promise<T>): Promise<T> =>
    withScratch("sheets", async (dir) => use(await drawSheets(video, moments, dir, await draw(video, signal, details))));

  return {
    async check(input, job = {}) {
      const prepared = await ready(input, job, job.layout ?? true);
      return { ok: !hasErrors(prepared.problems), ...report(prepared) };
    },

    async preview(input, out, job = {}) {
      const prepared = await ready(input, job);
      const { video } = prepared;
      protect(prepared.files, out);
      checkTimes(video, job.at);
      const label = (time: number): string => video.layers.find((l) => l.kind === "scene" && time >= l.start && time < l.end)?.id ?? "";
      const moments = job.at?.map((time) => ({ time, label: label(time) })) ?? pickMoments(video);
      await withScratch("preview", async (dir) => {
        const frames = await drawFrames(video, moments.map((m) => m.time), job.framesDir ? resolve(job.framesDir) : dir, await draw(video, job.signal, prepared.details));
        await contactSheet(frames.map((path, i) => ({ path, label: `${moments[i]!.time.toFixed(2)}s ${moments[i]!.label}`.trim() })), out, video);
      });
      return { out, moments, ...report(prepared) };
    },

    async frames(input, seconds, dir, job = {}) {
      const { video, details } = await ready(input, job, false);
      checkTimes(video, seconds);
      return drawFrames(video, seconds, dir, await draw(video, job.signal, details));
    },

    async render(input, out, job = {}) {
      const { onProgress, crf, preset, timeoutMs = 600_000 } = job;
      const started = performance.now();
      const since = (start: number): number => Math.round(performance.now() - start);
      onProgress?.({ stage: "prepare", progress: 0 });
      const prepared = await ready(input, job);
      const { video, problems } = prepared;
      if (job.logo) {
        const problem = fileProblem(job.logo.path, mediaRoots);
        if (problem) throw new FleeceError({ ...problem, where: "logo", severity: "error" });
      }
      protect(job.logo ? [...prepared.files, job.logo.path] : prepared.files, out);
      const timings = { prepare: since(started), overlay: 0, soundtrack: 0, encode: 0, total: 0 };

      const stop = new AbortController();
      const signal = job.signal ? AbortSignal.any([job.signal, stop.signal]) : stop.signal;
      return withScratch("render", async (dir) => {
        const [overlay, soundtrack] = [join(dir, "overlay.mov"), join(dir, "sound.wav")];
        const timed = async <T>(stage: "overlay" | "soundtrack", work: Promise<T>): Promise<T> => {
          const start = performance.now();
          const result = await work;
          timings[stage] = since(start);
          return result;
        };
        const drawing = video.layers.length === 0 ? undefined : timed("overlay", captureOverlay(video, overlay, {
          browser: await browser(), signal, timeoutMs, compact: true,
          onProgress: (done, total) => onProgress?.({ stage: "draw", progress: PREPARED + (DRAWN - PREPARED) * (done / total) }),
        }));
        const mixing = timed("soundtrack", mixSoundtrack(video, soundtrack, { cacheDir, details: prepared.details, signal, timeoutMs }));
        const both = Promise.all([drawing, mixing]);
        // When one fails, the other must be over before its folder goes.
        await both.catch((error: unknown) => { stop.abort(error); return Promise.allSettled([drawing, mixing]); });
        const [drawn, loudness] = await both;
        problems.push(...(drawn?.problems ?? []).filter((p) => !problems.some((q) => q.code === p.code && q.where === p.where && q.message === p.message)));

        const encoding = performance.now();
        await renderVideo(video, drawn && overlay, soundtrack, out, {
          logo: job.logo,
          crf, preset, threads, details: prepared.details, signal, timeoutMs,
          onFrames: (done) => onProgress?.({ stage: "encode", progress: DRAWN + (1 - DRAWN) * Math.min(1, done / video.frames) }),
        });
        timings.encode = since(encoding);
        timings.total = since(started);
        const templates = Object.fromEntries(video.layers.map(({ template }) => [template.id, template.sha256]));
        return {
          out, ...report(prepared), timings,
          loudness: { input: loudness.inputLufs, output: loudness.outputLufs, truePeak: loudness.truePeak },
          versions: { engine: engineVersion(), ...(drawn ? { chrome: (await browser()).version } : {}), ffmpeg: await ffmpegVersion(), templates },
        };
      });
    },

    async plan(input, model, { signal, ...wishes } = {}) {
      const { project: given, probes, details, library } = await ready(input, { signal }, false);
      const project = wishes.extras?.pictures ? await withShots(given, signal) : given;
      const { video } = await prepare(uncropped(project, probes), { templatesDir, mediaRoots, maxDuration, library, details, signal });
      const crops = project.clips.some((clip) => clip.layout !== "fit");
      const times = looks(timelineOf(project, probes), project, crops ? undefined : 24);
      return withSheets(video, times.map((time, i) => ({ time, label: crops ? `picture ${i + 1}` : "" })), signal, details, (frames) => withMoments(wishes.extras?.beside?.length ? [] : wishes.recording ?? [], (sheets) => planVideo({
        project, probes, library, frames: [...frames, ...sheets], ...(crops ? { moments: times } : {}), signal, ...wishes,
        ...(sheets.length > 0 ? { extras: { ...wishes.extras, recording: wishes.recording!.length } } : {}),
      }, model)));
    },

    async review(input, model, { signal, context } = {}) {
      const { project, probes, details, video } = await ready(input, { signal });
      const count = Math.min(48, Math.max(8, Math.ceil(video.duration * 1.2)));
      return withSheets(video, pickMoments(video, count), signal, details, (frames) => reviewVideo({ project, probes, frames, signal, ...(context ? { context } : {}) }, model));
    },

    async close() {
      closed = true;
      await (await opened?.catch(() => undefined))?.close();
    },
  };
}

/** Where the camera cuts, for sources nobody looked at yet: footage that cuts all the time has its own pictures. */
async function withShots(project: Project, signal: AbortSignal | undefined): Promise<Project> {
  const sources = await Promise.all(Object.entries(project.sources).map(async ([name, source]) => [name, source.shots ? source : { ...source, shots: await detectShots(source.path, { signal }) }] as const));
  return { ...project, sources: Object.fromEntries(sources) };
}

/** Other moments of the recording on numbered sheets, for as long as the model looks at them. */
function withMoments<T>(pictures: string[], use: (sheets: string[]) => Promise<T>): Promise<T> {
  if (pictures.length === 0) return use([]);
  return withScratch("moments", async (dir) => {
    const starts = Array.from({ length: Math.ceil(pictures.length / MOMENTS) }, (_, i) => i * MOMENTS);
    return use(await Promise.all(starts.map(async (start) => {
      const sheet = join(dir, `moments${start}.jpg`);
      await contactSheet(pictures.slice(start, start + MOMENTS).map((path, i) => ({ path, label: `moment ${start + i + 1}` })), sheet, { width: 1600, height: 900 });
      return sheet;
    })));
  });
}
const MOMENTS = 20;

/** The bare cut as the camera saw it, so that a model can judge the footage, and choose what the crop shows. */
function uncropped(project: Project, probes: Record<string, ProbeInfo>): Project {
  const first = project.sources[project.clips[0]!.source ?? "main"]!, { width, height } = probes[first.path]!;
  const side = (pixels: number): number => Math.max(128, 2 * Math.round((480 * pixels) / Math.max(width, height)));
  return {
    ...project, size: { width: side(width), height: side(height) }, scenes: [], media: [], captions: false, punches: [],
    clips: project.clips.map(({ focus: _, focus2: __, ...clip }) => ({ ...clip, layout: "fit", push: 0 })),
  };
}

/** Refuses an output that is one of the files the video is made from, under whatever name. */
function protect(files: string[], out: string): void {
  const find = (path: string) => statSync(path, { throwIfNoEntry: false });
  const old = find(out);
  if (!old || !files.some((path) => { const file = find(path); return file?.ino === old.ino && file.dev === old.dev; })) return;
  throw new FleeceError({ code: "output-is-source", severity: "error", where: out, message: "The output would replace a file the video is made from.", fix: "Choose another name for the output." });
}

function checkTimes({ duration }: ResolvedVideo, at: number[] = []): void {
  const beyond = at.find((time) => !(time >= 0 && time <= duration));
  if (beyond === undefined) return;
  throw new FleeceError({ code: "time-out-of-range", severity: "error", where: "at", message: `There is no frame at ${beyond} s: the video has ${duration.toFixed(2)} s.`, fix: `Use times from 0 to ${duration.toFixed(2)}.` });
}
