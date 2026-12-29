import { stat } from "node:fs/promises";
import { inspectLayers, type Browser } from "../capture/index.ts";
import { checkFacts } from "../director/index.ts";
import { FleeceError, hasErrors, type Problem } from "../errors.ts";
import { probeDetails, type MediaDetails } from "../media/probe.ts";
import { fileProblem, isSoundFile, loadProject, resolveProject, validateProject, type ParsedVideo } from "../project/index.ts";
import { loadLibrary, loadProjectLibrary, type Library } from "../template/index.ts";
import type { ProbeInfo, Project, ResolvedVideo } from "../types.ts";

/** The path of video.html or project.json, or the project itself. */
export type Input = string | Project;

export interface Prepared {
  /** Without the scenes and b-roll that had to be left out. */
  project: Project;
  video: ResolvedVideo;
  library: Library;
  probes: Record<string, ProbeInfo>;
  /** Full probe details from this prepare() run, reusable by mixSoundtrack and renderVideo. */
  details: Record<string, MediaDetails>;
  problems: Problem[];
  /** Ids of scenes, b-roll and caption groups that are not in the video because they had errors. */
  dropped: string[];
  /** Everything the video is made from, so that no output replaces it. */
  files: string[];
}

export interface PrepareContext {
  templatesDir?: string;
  mediaRoots?: string[];
  maxDuration?: number;
  /** Any error at all stops the job, instead of leaving out the scene that has it. */
  strict?: boolean;
  /** Looks at every scene in Chrome, too. Left out, only what can be known without drawing is checked. */
  browser?: () => Promise<Browser>;
  /** Load and validate every template in templatesDir eagerly (needed by plan() for the template catalog). */
  allTemplates?: boolean;
  /** Already-loaded library to reuse within the same engine operation (e.g., plan()'s uncropped pass). */
  library?: Library;
  /** Already-probed media details to reuse within the same engine operation. */
  details?: Record<string, MediaDetails>;
  signal?: AbortSignal;
}

/**
 * Everything between a project and the renderers: opens the files, checks facts and layout, and leaves out scenes with
 * errors. Throws a FleeceError when there is no video to make.
 */
export async function prepare(input: Input, context: PrepareContext): Promise<Prepared> {
  const { mediaRoots, maxDuration, strict = false, signal } = context;
  const { project: opened, problems: loading, locate, files: read = [] } = await open(input, mediaRoots);
  const place = (problems: Problem[]): Problem[] => (locate ? problems.map((p) => ({ ...p, where: locate(p.where) })) : problems);
  try {
    const { library, problems: templates } = context.library
      ? { library: context.library, problems: [] }
      : context.allTemplates
        ? loadLibrary(context.templatesDir, opened.templates)
        : loadProjectLibrary(context.templatesDir, opened.templates, neededTemplates(opened));
    const { project: readable, probes, details, problems: files } = await readMedia(opened, mediaRoots, context.details);
    const found = [...loading, ...place([...templates, ...files])];
    const leftOut = files.flatMap((p) => p.scene ?? []);
    // resolveProject checks the project again and would repeat what loading already said about a scene, without the line.
    const reported = new Set(loading.flatMap((p) => (p.severity === "error" ? p.scene ?? [] : [])));
    const resolve = (project: Project) => {
      signal?.throwIfAborted();
      const { video, problems, dropped } = resolveProject(project, { library, probes, mediaRoots, maxDuration });
      return { project: without(project, dropped), video, dropped, problems: place(problems.filter((p) => p.scene === undefined || !reported.has(p.scene))) };
    };

    let now = resolve(readable);
    /** Leaves out the scenes that have errors, and says whether that changed the video. */
    const drop = (problems: Problem[]): boolean => {
      found.push(...place(problems));
      const ids = [...new Set(problems.flatMap((p) => (p.severity === "error" ? p.scene ?? [] : [])))];
      if (ids.length === 0) return false;
      leftOut.push(...ids);
      // Resolved again, so that captions and other scenes can use the room.
      found.push(...now.problems);
      now = resolve(without(now.project, ids));
      return true;
    };
    leftOut.push(...now.dropped);
    drop(checkFacts(now.project, library));
    drop(await checkPictures(now.video, details));
    // When a scene is left out, others move, and have to be looked at again.
    for (let changed = true; changed && context.browser && now.video.layers.length > 0;) {
      changed = drop(await inspectLayers(now.video, { browser: await context.browser(), signal }));
    }

    const problems = unique([...found, ...now.problems]);
    if (strict && hasErrors(problems)) throw new FleeceError(problems);
    return { project: now.project, video: now.video, library, probes, details, problems, dropped: [...new Set([...leftOut, ...now.dropped])], files: [...read, ...filesOf(opened, now.video)] };
  } catch (error) {
    if (!(error instanceof FleeceError)) throw error;
    throw new FleeceError(unique([...loading, ...place(error.problems)]));
  }
}

function neededTemplates(project: Project): Set<string> {
  const ids = new Set<string>();
  for (const scene of project.scenes ?? []) {
    if (typeof scene?.template === "string" && scene.template) ids.add(scene.template);
  }
  if (project.captions !== false) ids.add(project.captions?.template ?? "caption-pop@1");
  if ((project.media ?? []).some((item) => typeof item?.credit === "string" && item.credit.trim())) ids.add("credit@1");
  if (project.wave?.levels && /[1-9]/.test(project.wave.levels)) ids.add("wave@1");
  return ids;
}

const toProbeInfo = ({ duration, width, height, fps, hasAudio, hasVideo, hdr, rotation, still }: MediaDetails): ProbeInfo =>
  ({ duration, width, height, fps, hasAudio, hasVideo, hdr, rotation, still });

async function open(input: Input, roots?: string[]): Promise<ParsedVideo & { project: Project }> {
  const parsed: ParsedVideo = typeof input === "string" ? await loadProject(input, roots) : validateProject(input);
  if (!parsed.project) throw new FleeceError(parsed.problems);
  return { ...parsed, project: parsed.project };
}

const filesOf = ({ sources, media = [], audio }: Project, video: ResolvedVideo): string[] => [
  ...Object.values(sources).map((source) => source.path),
  ...media.flatMap((item) => item?.path ?? []),
  ...(audio?.music ? [audio.music.path] : []),
  ...(audio?.sounds ?? []).map((cue) => cue.sound).filter(isSoundFile),
  ...video.layers.flatMap((layer) => Object.values(layer.expanded.assets)),
];

function without(project: Project, ids: string[]): Project {
  // A faulty entry can be anything, even null. Without an id it goes by its position.
  const stays = (item: { id: string } | null, i: number): boolean => !ids.includes(item?.id || String(i));
  return {
    ...project,
    ...(project.scenes ? { scenes: project.scenes.filter(stays) } : {}),
    ...(project.media ? { media: project.media.filter(stays) } : {}),
  };
}

/**
 * Probes every file FFmpeg will open. A source that cannot be read stops the job; b-roll, music and sounds are left
 * out. Those that are missing or not allowed are resolveProject's to report.
 */
async function readMedia(
  project: Project,
  roots?: string[],
  knownDetails?: Record<string, MediaDetails>,
): Promise<{ project: Project; probes: Record<string, ProbeInfo>; details: Record<string, MediaDetails>; problems: Problem[] }> {
  const probes: Record<string, ProbeInfo> = {};
  const details: Record<string, MediaDetails> = {};
  const pending = new Map<string, Promise<MediaDetails>>();
  const problems: Problem[] = [];
  const fatal: Problem[] = [];
  const getDetails = (path: string): Promise<MediaDetails> => {
    const existing = details[path] ?? knownDetails?.[path];
    if (existing) {
      details[path] = existing;
      probes[path] ??= toProbeInfo(existing);
      return Promise.resolve(existing);
    }
    let work = pending.get(path);
    if (!work) {
      work = probeDetails(path).then((info) => {
        details[path] = info;
        probes[path] = toProbeInfo(info);
        return info;
      });
      pending.set(path, work);
    }
    return work;
  };
  const read = async (path: unknown, report: (problem: Problem) => void, needs: "hasAudio" | "hasVideo"): Promise<boolean> => {
    if (typeof path !== "string" || fileProblem(path, roots)) return true;
    try {
      const info = await getDetails(path);
      if (info[needs]) return true;
      report(needs === "hasAudio"
        ? { code: "media-no-sound", severity: "error", where: path, message: "The file has no sound.", fix: "Use an audio file, or a video that has sound." }
        : { code: "media-no-picture", severity: "error", where: path, message: "The file has sound but no picture.", fix: "Use a video or a picture here; put sound files under music or sounds." });
    } catch (error) {
      if (!(error instanceof FleeceError)) throw error;
      for (const problem of error.problems) report(problem);
    }
    return false;
  };
  const warn = (where: string, what: string) => (p: Problem): void =>
    void problems.push({ ...p, severity: "warning", where, message: `${p.message} The video is made without this ${what}.` });

  await Promise.all(Object.entries(project.sources).map(([name, { path }]) => {
    const where = `sources.${name}.path`, problem = fileProblem(path, roots);
    if (problem) return fatal.push({ ...problem, severity: "error", where });
    return read(path, (p) => fatal.push({ ...p, where }), "hasVideo");
  }));
  if (fatal.length > 0) throw new FleeceError(fatal);

  const { media, audio } = project;
  await Promise.all((media ?? []).map((item) =>
    read(item?.path, (p) => problems.push({ ...p, where: `media.${item.id}.path`, scene: item.id }), "hasVideo")));
  const music = await read(audio?.music?.path, warn("audio.music.path", "music"), "hasAudio");
  const sounds = await Promise.all((audio?.sounds ?? []).map((cue, i) => read(cue.sound, warn(`audio.sounds.${i}.sound`, "sound"), "hasAudio")));
  const heard = !audio ? {} : {
    audio: { ...audio, ...(music ? {} : { music: undefined }), ...(audio.sounds && sounds.includes(false) ? { sounds: audio.sounds.filter((_, i) => sounds[i]) } : {}) },
  };
  return { project: without({ ...project, ...heard }, problems.flatMap((p) => p.scene ?? [])), probes, details, problems };
}

/** A picture of 40 million pixels takes 160 MB in Chrome. */
const PICTURE_LIMIT = { bytes: 20e6, pixels: 40e6 };

/** Pictures in scenes are drawn by Chrome, which would load anything they are, however large. */
async function checkPictures(video: ResolvedVideo, details: Record<string, MediaDetails>): Promise<Problem[]> {
  const uniquePaths = [...new Set(video.layers.flatMap(({ expanded }) => Object.values(expanded.assets)))];
  const reasons = new Map(await Promise.all(uniquePaths.map(async (path) => [path, await pictureProblem(path, details)] as const)));
  const problems: Problem[] = [];
  for (const { id, expanded } of video.layers) {
    for (const path of Object.values(expanded.assets)) {
      const reason = reasons.get(path);
      if (reason) problems.push({ ...reason, severity: "error", where: `scenes.${id}.props`, scene: id, message: `${path}: ${reason.message}` });
    }
  }
  return problems;
}

async function pictureProblem(path: string, details: Record<string, MediaDetails>): Promise<{ code: string; message: string; fix: string } | undefined> {
  if (/\.svg$/i.test(path)) return { code: "picture-not-allowed", message: "Scenes cannot show SVG files.", fix: "Save it as PNG." };
  const { size } = await stat(path);
  if (size <= PICTURE_LIMIT.bytes) {
    try {
      const { width, height } = details[path] ?? (details[path] = await probeDetails(path));
      if (width * height <= PICTURE_LIMIT.pixels) return undefined;
    } catch (error) {
      if (!(error instanceof FleeceError)) throw error;
      return error.problems[0];
    }
  }
  return { code: "picture-too-big", message: "The picture is too large.", fix: `Make it smaller than ${PICTURE_LIMIT.pixels / 1e6} million pixels and ${PICTURE_LIMIT.bytes / 1e6} MB. The video has 1080 x 1920 pixels.` };
}

const unique = (problems: Problem[]): Problem[] => [...new Map(problems.map((p) => [`${p.code} ${p.where} ${p.message}`, p])).values()];
