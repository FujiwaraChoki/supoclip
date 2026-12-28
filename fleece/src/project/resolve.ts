import { FleeceError, hasErrors, type Problem } from "../errors.ts";
import { clipFocus, cutSizes, frameLayout, gradeShots, overlap, placeCaptions, toFrame, trackSubjects, widestCrop, DESIGN_WIDTH, type CaptionSlot, type FacesAt, type FrameLayout, type Placed } from "../layout/index.ts";
import { nearest } from "../nearest.ts";
import { loadTheme } from "../runtime/index.ts";
import { expandTemplate, type Library } from "../template/index.ts";
import type {
  Box, CaptionsOptions, Entrance, FaceSample, FocusKey, Framing, MediaItem, OutputWord, ProbeInfo, Project, PropSpec, Rect, RegionName, ResolvedClip, ResolvedLayer, ResolvedMedia, ResolvedVideo, ResolveResult, SceneItem,
  SoundCue, SoundName, Subject, Template, Theme,
} from "../types.ts";
import { captionWords, groupWords, setType, usualGroup, withoutTold, type CaptionGroup } from "./captions.ts";
import { fileProblem } from "./paths.ts";
import { error, seconds, warning } from "./problems.ts";
import { nameList, OPENING, placeScene, timeScene, untangle, type TimedScene } from "./scenes.ts";
import { createTimeline, type Timeline } from "./timeline.ts";
import { isSoundFile, validateProject } from "./validate.ts";

export interface ResolveContext {
  library: Library;
  /** What probing found, by source path. */
  probes: Record<string, ProbeInfo>;
  /** Fail when a scene has an error, instead of leaving it out. */
  strict?: boolean;
  /** Only files in these folders may be used. */
  mediaRoots?: string[];
  /** Seconds the finished video may have. Default 900. */
  maxDuration?: number;
}

/** Everything about a video that does not depend on its scenes. An editor keeps it while scenes change. */
export interface Stage {
  project: Project;
  library: Library;
  mediaRoots: string[] | undefined;
  timeline: Timeline;
  theme: Theme;
  layout: FrameLayout;
  clips: ResolvedClip[];
  media: ResolvedMedia[];
  /** Where faces are on the finished frame, unless b-roll covers them. */
  faces: FacesAt[];
  /** Output times where the picture changes: a new clip, or a new shot inside one. */
  cuts: number[];
  /** Output times where the same picture suddenly has another size altogether: a small camera that fills the frame, and back. */
  leaps: number[];
  problems: Problem[];
  dropped: string[];
}

const DEFAULT_CAPTIONS = "caption-pop@1";
/** A small line, a large one and another small one. */
const TYPESET = 280;
/** Where captions of a kind stand when nothing is in the way, if not low in the picture: small ones close to where people look. */
const HOMES: Record<string, number> = { "caption-short": 0.6 };
/** The headline beside captions like that is as small as they are: two lines, which fit under them when a face fills the rest. */
const SMALL_TITLE = 200;
/** Captions like that are small, two lines at most. A taller box would find no room under the chin of a close-up. */
const ONE_LINE = 150;
const homeOf = ({ captions }: Project): number | undefined => (captions === false ? undefined : HOMES[(captions?.template ?? DEFAULT_CAPTIONS).split("@")[0]!]);
/** With hardly a face in the video, what it shows stands in the middle, so the captions go lower. */
const FEW_FACES = 0.25;
const facesSeen = ({ sources }: Project): number => {
  const samples = Object.values(sources).flatMap((source) => source.faces ?? []);
  return samples.length === 0 ? 1 : samples.filter((s) => s.faces.length > 0).length / samples.length;
};
const hasParts = (template: Template | undefined): boolean => template?.props.find((p) => p.name === "words")?.fields?.some((f) => f.name === "part") ?? false;
const typesetBy = (library: Library, { captions }: Project): boolean => captions !== false && hasParts(library.get(captions?.template ?? DEFAULT_CAPTIONS));
const WHOLE: Record<"voice" | "loudness" | "truePeak", number> = { voice: 1, loudness: -14, truePeak: -1 };

/** How far below the line between a camera and what is under it the middle of a caption stands, in pixels: right under the line. */
const UNDER = 74;
/** The same above the line, on whoever is filmed, where all of the picture under it has to be read. */
const OVER = 76;
/**
 * Where a streamer's camera on top meets the game for most of the video. Eyes go back and forth between the two there,
 * so captions stand on that line. Undefined for any other picture.
 */
function seamOf(project: Project, aspect: number): number | undefined {
  const panels = project.clips.flatMap((clip) => clip.framing?.panels ?? []);
  const long = (list: typeof panels): number => list.reduce((sum, p) => sum + p.end - p.start, 0);
  const stacked = panels.filter(({ face }) => face && face.y < 0.05 && face.w > 0.9 && face.y + face.h > 0.2 && face.y + face.h < 0.7);
  if (stacked.length === 0 || long(stacked) < long(panels) / 2) return undefined;
  const { face, read } = stacked.reduce((a, b) => (b.end - b.start > a.end - a.start ? b : a));
  return face!.y + face!.h + (read ? -OVER : UNDER) / (aspect * DESIGN_WIDTH);
}

/** Checks a project and works out its timeline, crops and b-roll. Throws a FleeceError when there is no video to make. */
export function createStage(input: Project, { library, probes, mediaRoots, maxDuration }: Omit<ResolveContext, "strict">): Stage {
  const { project, problems } = validateProject(input);
  if (!project) throw new FleeceError(problems);
  const { width, height } = project.size ?? { width: 1080, height: 1920 };
  const at = project.captions === false ? undefined : project.captions?.position;
  const layout = frameLayout((height / width) * DESIGN_WIDTH, typeof at === "number" ? at : undefined, typesetBy(library, project) ? TYPESET : homeOf(project) === undefined ? undefined : ONE_LINE, seamOf(project, height / width) ?? (facesSeen(project) < FEW_FACES ? undefined : homeOf(project)), homeOf(project) === undefined ? undefined : SMALL_TITLE);
  const broken = new Set(problems.filter((p) => p.severity === "error").map((p) => p.scene));

  const fatal = Object.entries(project.sources).flatMap(([name, source]) => {
    const problem = mediaRoots && fileProblem(source.path, mediaRoots);
    // A source that was probed exists; only its folder still matters.
    return problem && problem.code !== "missing-file" ? [error(problem.code, `sources.${name}.path`, problem.message, problem.fix)] : [];
  });
  const timeline = createTimeline(project, probes, maxDuration);
  for (const clip of timeline.clips) {
    if (!probes[clip.path]!.hasVideo) fatal.push(error("no-picture", `clips.${clip.index}.source`, `Source "${clip.source}" has sound but no picture.`, "Use a video file as the source."));
  }
  let theme: Theme | undefined;
  try {
    theme = loadTheme(project.theme);
  } catch (e) {
    if (!(e instanceof FleeceError)) throw e;
    fatal.push(...e.problems);
  }
  problems.push(...timeline.problems, ...fatal);
  if (!theme || hasErrors(fatal) || hasErrors(timeline.problems)) throw new FleeceError(problems);

  const { frame } = layout;
  const subjects = new Map(Object.entries(project.sources).map(([name, s]) => [name, trackSubjects(s.subjects ?? [], s.faces ?? [], s.shots ?? [])]));
  const clips = timeline.clips.map((clip): ResolvedClip => {
    const written = project.clips[clip.index]!, source = project.sources[clip.source]!, probe = probes[clip.path]!;
    const mode = written.layout ?? "fill";
    const { focus, focus2, missingPerson } = clipFocus({
      clip, layout: mode, focus: written.focus ?? "auto", ...(written.focus2 ? { focus2: written.focus2 } : {}), push: written.push ?? 0,
      source: { w: probe.width, h: probe.height }, frame, faces: source.faces ?? [], subjects: subjects.get(clip.source)!, shots: source.shots ?? [], fps: timeline.fps,
    });
    if (missingPerson) {
      problems.push(warning("split-one-person", `clips.${clip.index}.layout`, "The split screen has a moment without two people side by side, so one half shows the middle of the picture.", 'Use layout "fill", or set `focus` and `focus2` yourself.'));
    }
    const { index: _, ...times } = clip;
    return { ...times, layout: mode, focus, focus2, volume: written.volume ?? 1 };
  });
  const strong = new Set((project.punches ?? []).flatMap(({ at }) => {
    const t = timeline.time(at, "punches").seconds;
    return t === undefined ? [] : timeline.words.filter((w) => Math.abs(w.start - t) < 0.02);
  }));
  const cuts = [...new Set([...timeline.cuts, ...clips.flatMap((clip) => [...shotCuts(project, clip, timeline), ...cropCuts(clip, timeline)])])].sort((a, b) => a - b);

  const leaps: number[] = [];
  // Another size of the same picture is no cut to anything else: captions stay where they are, unless it is a leap.
  clips.forEach((clip, i) => {
    const { framing, grade } = project.clips[timeline.clips[i]!.index]!, source = project.sources[clip.source]!, probe = probes[clip.path]!;
    const toOutput = (t: number): number => clip.start + (t - clip.from) / clip.speed;
    const samples = (source.faces ?? []).filter((s) => s.t >= clip.from && s.t < clip.to).map((s) => ({ ...s, t: toOutput(s.t) }));
    const edges = [clip.start, ...shotCuts(project, clip, timeline), clip.end];
    const shots = edges.slice(1).map((end, n) => ({ start: edges[n]!, end }));
    if (grade === "auto") clip.grade = gradeShots(shots, samples);
    if (!framing || clip.layout !== "fill") return;
    const within = (t: number): boolean => t > clip.from && t < clip.to;
    clip.focus = cutSizes({
      focus: clip.focus, shots, faces: samples, fps: timeline.fps, energy: framing.energy ?? "bold",
      crop: widestCrop({ w: probe.width, h: probe.height }, frame),
      beats: timeline.words.filter((w) => w.start >= clip.start && w.start < clip.end).map((w) => ({ text: w.text, start: w.start, end: w.end, strong: strong.has(w) })),
      jumps: (framing.jumps ?? []).filter(within).map(toOutput),
      // A smaller picture is as large as it needs to be: closer, it would lose the words at its sides.
      panels: [...(framing.panels ?? []), ...(framing.fitted ?? []).map(({ start, end }) => ({ start, end, still: true }))].map((p) => ({ ...p, start: toOutput(p.start), end: toOutput(p.end) })),
    });
    leaps.push(...clip.focus.filter((key, n, keys) => key.ease === "cut" && n > 0 && Math.abs(Math.log(zoomOf(key) / zoomOf(keys[n - 1]!))) > LEAP).map((key) => timeline.snap(key.t)));
  });

  const stage: Stage = { project, library, mediaRoots, timeline, theme, layout, clips, media: [], faces: [], cuts, leaps, problems, dropped: [] };
  stage.media = resolveMedia(stage, probes, broken);
  // Another picture on top is a cut like any other.
  stage.cuts = [...new Set([...cuts, ...stage.media.flatMap((m) => [m.start, m.end])])].filter((t) => t > 0 && t < timeline.duration).sort((a, b) => a - b);
  stage.faces = clips.flatMap((clip, i) => facesOf(project, clip, probes[clip.path]!, subjects.get(clip.source)!, stage, project.clips[timeline.clips[i]!.index]!.framing));
  return stage;
}

/** Closer sizes of a person end well below this. A camera in the corner that fills the frame is far above it. */
const LEAP = Math.log(1.8);
const zoomOf = (key: FocusKey): number => key.zoom ?? 1;

const shotCuts = (project: Project, clip: ResolvedClip, timeline: Timeline): number[] =>
  (project.sources[clip.source]!.shots ?? []).filter((s) => s.start > clip.from && s.start < clip.to)
    .map((s) => timeline.snap(clip.start + (s.start - clip.from) / clip.speed)).filter((t) => t > clip.start && t < clip.end);

/** Where the crop jumps to something else, the viewer sees a cut like any other. */
const cropCuts = (clip: ResolvedClip, timeline: Timeline): number[] =>
  clip.focus.filter((k) => k.ease === "cut").map((k) => timeline.snap(k.t)).filter((t) => t > clip.start && t < clip.end);

/** Of the time: with a face on screen for longer than this, a clip is about people. */
const SOMEBODY = 0.15;
function facesOf(project: Project, clip: ResolvedClip, probe: ProbeInfo, subjects: Subject[], { layout, media }: Stage, { panels, fitted, writing, busy }: Framing = {}): FacesAt[] {
  const { faces = [] } = project.sources[clip.source]!;
  const named = new Map(subjects.map((s) => [s.t, s]));
  const known: FaceSample[] = faces.length > 0 ? faces : subjects.map(({ t }) => ({ t, faces: [] }));
  // A screen recording has nobody in it, but words to keep off.
  const samples = known.length > 0 || !(writing?.length || fitted?.length || busy?.length) ? known
    : Array.from({ length: Math.ceil((clip.to - clip.from) * 3) }, (_, i) => ({ t: clip.from + i / 3, faces: [] }));
  const during = samples.filter((s) => s.t >= clip.from && s.t < clip.to);
  // Grass behind somebody who is filmed now and then is no reason to put the captions on their forehead.
  const nobody = during.filter((s) => s.faces.length > 0).length <= SOMEBODY * during.length;
  return during.map(({ t, faces }) => {
    const at = clip.start + (t - clip.from) / clip.speed;
    const covers = media.filter((m) => at >= m.start && at < m.end && m.fit === "cover").map((m) => m.box);
    const visible = (rect: Rect): Box[] => toFrame(rect, clip, { w: probe.width, h: probe.height }, layout.frame, at).filter((b) => !covers.some((c) => overlap(b, c) > 0.5 * b.w * b.h));
    const [subject] = named.has(t) ? visible(named.get(t)!) : [];
    // Somebody who leans out of their camera is cut off at its edge, but the detector guesses the rest of the face.
    const panel = panels?.find((p) => p.face && t >= p.start && t < p.end)?.face;
    const shown = panel ? faces.flatMap((f) => (f.x + f.w / 2 > panel.x && f.x + f.w / 2 < panel.x + panel.w && f.y < panel.y + panel.h && f.y + f.h > panel.y ? inside(f, panel) : f)) : faces;
    const board = panels?.find((p) => p.read && p.face && t >= p.start && t < p.end)?.face, under = board && { x: 0, y: board.y + board.h, w: 1, h: 1 - board.y - board.h };
    const small = fitted?.find((p) => t >= p.start && t < p.end)?.picture ?? under, { w, h } = layout.frame;
    const lines = (writing ?? []).filter((l) => t >= l.start && t < l.end).flatMap((l) => visible(l.box));
    const strips = (nobody && busy?.find((b) => t >= b.start && t < b.end)?.strips) || [];
    const seen = strips.flatMap((share, i) => (share > 0 ? visible({ x: 0, y: i / strips.length, w: 1, h: 1 / strips.length }).map((box) => ({ box, share })) : []));
    return { t: at, boxes: shown.flatMap(visible), ...(seen.length > 0 ? { busy: seen } : {}), ...(lines.length > 0 ? { writing: lines } : {}), ...(subject ? { subject } : {}), ...(small ? { small: { x: small.x * w, y: small.y * h, w: small.w * w, h: small.h * h } } : {}) };
  });
}

/** More changes than this, and captions stay where they are. */
const SHAPES = 4;
/** Where the footage starts or stops being a small picture between blurred bars, or two pictures one above the other. */
function reshaped({ project, clips, timeline }: Stage): number[] {
  const shapes = clips.map((_, i) => project.clips[timeline.clips[i]!.index]!.framing);
  const at = clips.flatMap((clip, i) => [...(shapes[i]?.fitted ?? []), ...(shapes[i]?.panels ?? []).filter((p) => !p.face)].flatMap(({ start, end }) => [start, end])
    .filter((t) => t > clip.from + 0.1 && t < clip.to - 0.1).map((t) => timeline.snap(clip.start + (t - clip.from) / clip.speed)));
  const once = [...new Set(at)];
  return once.length <= SHAPES ? once : [];
}

const inside = (f: Rect, panel: Rect): Rect => {
  const x = Math.max(f.x, panel.x), y = Math.max(f.y, panel.y);
  return { x, y, w: Math.min(f.x + f.w, panel.x + panel.w) - x, h: Math.min(f.y + f.h, panel.y + panel.h) - y };
};

function drop(stage: Stage, id: string): void {
  if (!stage.dropped.includes(id)) stage.dropped.push(id);
}

function resolveMedia(stage: Stage, probes: Record<string, ProbeInfo>, broken: Set<string | undefined>): ResolvedMedia[] {
  const { project, timeline, layout, problems } = stage;
  return (project.media ?? []).flatMap((item, i): ResolvedMedia[] => {
    if (broken.has(item?.id || String(i))) return drop(stage, item?.id || String(i)), [];
    const where = `media.${item.id}`;
    const start = timeline.time(item.start, `${where}.start`, { scene: item.id });
    const end = timeline.time(item.end, `${where}.end`, { scene: item.id, after: start.seconds ?? 0 });
    const own = [start.problem, end.problem].filter((p) => p !== undefined);
    const file = fileProblem(item.path, stage.mediaRoots);
    if (file) own.push(error(file.code, `${where}.path`, file.message, file.fix, item.id));
    const [a, b] = [timeline.snap(start.seconds ?? 0), timeline.snap(end.seconds ?? 0)];
    if (own.length === 0 && b <= a) own.push(error("scene-empty", `${where}.end`, `It ends at ${seconds(b)}, before it starts at ${seconds(a)}.`, "Make the end later than the start.", item.id));
    problems.push(...own);
    if (own.length > 0) return drop(stage, item.id), [];

    const kind = probes[item.path]?.still ? "image" : "video";
    const from = item.from ?? 0, length = probes[item.path]?.duration;
    if (kind === "video" && length !== undefined && from + b - a > length + 0.05) {
      problems.push(warning("media-too-short", `${where}.end`, `The video has ${seconds(Math.max(0, length - from))} left, but is shown for ${seconds(b - a)}.`, from >= length ? `Start it before ${seconds(length)} in the file.` : `End it ${seconds(b - a - (length - from))} earlier, or start it earlier in the file.`, item.id));
    }
    const { height: rows = 1920, width: columns = 1080 } = project.size ?? {};
    return [{
      id: item.id, path: item.path, kind, start: a, end: b, from, push: item.push ?? (kind === "image" ? 0.06 : 0), enter: item.enter ?? "cut",
      ...fitPicture(item, layout.media[item.region ?? "full"], probes[item.path] ?? { width: columns, height: rows }, columns / DESIGN_WIDTH),
    }];
  });
}

/** Magnified more than this, a photo looks soft on a phone. */
const SHARP = 2.9;
/** So much of the subject has to be in view. */
const SEEN = 0.5;

/**
 * How a picture fills its place. With "auto" a wide picture is cut to the frame only if its subject survives that and
 * it has the pixels for it. Otherwise it keeps the width it needs and stands in the middle of a blurred copy of itself.
 */
function fitPicture({ fit = "cover", subject }: MediaItem, box: Box, picture: { width: number; height: number }, scale: number): Pick<ResolvedMedia, "box" | "fit" | "at" | "front"> {
  const at = subject ? { x: subject.x + subject.w / 2, y: subject.y + subject.h / 2 } : { x: 0.5, y: 0.5 };
  if (fit !== "auto") return { box, fit, at };
  const aspect = picture.width / picture.height;
  const enlarged = (h: number): number => Math.max((box.w * scale) / picture.width, (h * scale) / picture.height);
  const natural = Math.min(box.h, box.w / aspect), needed = Math.max(0.3, (subject?.w ?? 0.5) * SEEN);
  // The tallest crop that is still wide enough for the subject and not blown up too far.
  let h = Math.min(box.h, box.w / (aspect * Math.min(1, needed)));
  if (enlarged(h) > SHARP) h = Math.max(natural, Math.min(h, (SHARP * picture.height) / scale));
  // A narrow rest of blur above and below looks like a mistake.
  if (h > 0.86 * box.h) return { box, fit: "cover", at };
  return { box, fit: "cover", at, front: { x: box.x, w: box.w, h: Math.round(h), y: box.y + Math.round((box.h - h) * 0.42) } };
}

/** What a picture sounds like when it arrives, how loud, and after how many seconds the sound is at its loudest. */
const ARRIVALS: Record<Entrance, { sound: SoundName; volume: number; peak: number } | undefined> = {
  cut: undefined, slide: { sound: "swoosh", volume: 0.9, peak: 0.12 }, zoom: { sound: "whoosh", volume: 0.75, peak: 0.26 },
};

const CREDIT = "credit@1";
/** The name of whoever made a picture, in the corner while it is shown. A picture whose licence asks for it is not shown without. */
function resolveCredits(stage: Stage): ResolvedLayer[] {
  const { project, library, layout, problems } = stage;
  const layers: ResolvedLayer[] = [];
  stage.media = stage.media.filter(({ id, start, end }) => {
    const text = project.media?.find((item) => item.id === id)?.credit?.trim();
    if (!text) return true;
    const { template, problems: missing } = findTemplate(library, CREDIT, "scene", `media.${id}.credit`, id);
    const draft = { id: `credit-${id}`, props: { text }, anchors: {}, start, end };
    const { expanded, problems: own } = template ? expand(stage, template, draft, `media.${id}.credit`) : { problems: missing };
    problems.push(...own);
    if (!template || !expanded || hasErrors(own)) return drop(stage, id), false;
    const { x, y, w } = layout.regions.top;
    layers.push({ ...draft, kind: "scene", template, region: "top", box: { x, y, w, h: 44 }, colors: {}, expanded });
    return true;
  });
  return layers;
}

const WAVE = "wave@1", WAVE_BOX = { x: 90, w: 900, h: 132 }, BAR = 14, BARS = 10;
/** The voice as bars that run past the middle, wherever no picture covers the footage. */
function resolveWave(stage: Stage, scenes: ResolvedLayer[]): ResolvedLayer[] {
  const { project, library, timeline, media, problems } = stage;
  const { levels, color = "#FFFFFF", y = 0.785 } = project.wave ?? { levels: "" };
  if (!/[1-9]/.test(levels)) return [];
  const { template, problems: missing } = findTemplate(library, WAVE, "scene", "wave");
  problems.push(...missing);
  if (!template) return [];
  const { x, w, h } = WAVE_BOX, half = w / 2, top = Math.round(y * stage.layout.frame.h - h / 2);
  const hidden = [...media, ...scenes].filter(({ box }) => overlap(box, { x, y: top, w, h }) > 0).map(({ start, end }) => ({ start, end })).sort((a, b) => a.start - b.start);
  const free: { start: number; end: number }[] = [];
  let at = 0;
  for (const { start, end } of [...hidden, { start: timeline.duration, end: timeline.duration }]) {
    if (start - at > 0.2) free.push({ start: at, end: start });
    at = Math.max(at, end);
  }
  return free.flatMap(({ start, end }, i): ResolvedLayer[] => {
    const place = (t: number): number => Math.round((half - t * BARS * BAR) * 100) / 100;
    const props = { said: color, begin: place(start), finish: place(end), length: Math.round((end - start) * 1000) / 1000 };
    const { expanded, problems: own } = expandTemplate(template, { props, anchors: {}, duration: end - start, where: "wave" });
    problems.push(...own);
    if (!expanded) return [];
    const reach = half / BAR;
    const bars = [...levels].flatMap((level, n) => {
      if (n < start * BARS - reach || n > end * BARS + reach) return [];
      const tall = 4 + (Number(level) / 9) * (h / 2 - 10);
      return `M${n * BAR + BAR / 2} ${(h / 2 - tall).toFixed(1)}V${(h / 2 + tall).toFixed(1)}`;
    }).join("");
    return [{
      id: `wave-${i + 1}`, kind: "scene", template, start, end, region: "bottom", colors: {}, props, anchors: {},
      box: { x, y: top, w, h }, expanded: { ...expanded, html: expanded.html.replaceAll("M0 0", bars) },
    }];
  });
}

/** A height given as a number is the only place there is, so its name does not matter. */
const captionPosition = (project: Project): "auto" | CaptionSlot | undefined => {
  if (project.captions === false) return undefined;
  const { position = "auto" } = project.captions ?? {};
  return typeof position === "number" ? "bottom" : position;
};

function findTemplate(library: Library, id: string, kind: Template["kind"], where: string, scene?: string): { template?: Template; problems: Problem[] } {
  const template = library.get(id);
  if (template?.kind === kind) return { template, problems: [] };
  const ids = library.all().filter((t) => t.kind === kind).map((t) => t.id);
  const [name] = id.split("@");
  const versions = ids.filter((other) => other.split("@")[0] === name);
  const close = versions.at(-1) ?? nearest(id, ids);
  const message = template ? `${id} is a ${template.kind} template, not a ${kind} template.`
    : versions.length > 0 ? `${name} has no version ${id.split("@")[1]}.` : `There is no template ${id}.`;
  return { problems: [error("unknown-template", where, message, close ? `Use "${close}".` : `Use one of: ${ids.join(", ") || "none are installed"}.`, scene)] };
}

function expand(stage: Stage, template: Template, layer: Pick<ResolvedLayer, "id" | "props" | "anchors" | "start" | "end">, where: string): { expanded?: ResolvedLayer["expanded"]; problems: Problem[] } {
  return expandTemplate(template, {
    props: layer.props, anchors: layer.anchors, duration: layer.end - layer.start, where, scene: layer.id, motion: stage.theme.motion,
    resolveAsset: (path) => {
      const problem = fileProblem(path, stage.mediaRoots);
      if (problem) throw new FleeceError(error(problem.code, `${where}.props`, problem.message, problem.fix, layer.id));
      return path;
    },
  });
}

const relative = (landings: Record<string, number>, start: number): Record<string, number> =>
  Object.fromEntries(Object.entries(landings).map(([key, t]) => [key, Math.round((t - start) * 1000) / 1000]));

type Neighbour = Placed & { id: string };

function timeOne(stage: Stage, item: SceneItem): { timed?: TimedScene; problems: Problem[] } {
  const { template, problems } = findTemplate(stage.library, item.template, "scene", `scenes.${item.id}.template`, item.id);
  return template ? timeScene(nameList(item, template), template, stage.timeline, stage.cuts) : { problems };
}

/** Whether captions will leave most of what is said meanwhile to the scene. Then it need not make room for them. */
function tells(stage: Stage, { template, scene, start, end }: TimedScene): boolean {
  if (!template.verbatim || template.name === OPENING) return false;
  const said = stage.timeline.words.filter((w) => w.start >= start && w.start < end).map((w) => ({ start: w.start, end: w.end, words: [{ ...w, shown: w.text, key: false }] }));
  return withoutTold(said, [{ start, end, text: textOf({ template, props: scene.props }) }]).length < said.length / 2;
}

function drawOne(stage: Stage, timed: TimedScene, others: Neighbour[]): { layer?: ResolvedLayer; problems: Problem[] } {
  const { place, problems } = placeScene(timed, { layout: stage.layout, faces: stage.faces, others, captions: tells(stage, timed) ? undefined : captionPosition(stage.project) });
  if (!place) return { problems };
  const { scene, template, start, end } = timed;
  const draft = { id: scene.id, props: scene.props, anchors: relative(timed.landings, start), start, end };
  const { expanded, problems: more } = expand(stage, template, draft, `scenes.${scene.id}`);
  problems.push(...more);
  if (!expanded || hasErrors(more)) return { problems };
  return { problems, layer: { ...draft, kind: "scene", template, box: place.box, region: place.region, colors: scene.colors ?? {}, expanded } };
}

/** One scene on its own, for an editor: the layer it becomes beside the others, or why it cannot be shown. */
export function resolveScene(item: SceneItem, stage: Stage, others: Neighbour[] = []): { layer?: ResolvedLayer; problems: Problem[] } {
  const { timed, problems } = timeOne(stage, item);
  if (!timed) return { problems };
  const drawn = drawOne(stage, timed, others.filter((o) => o.id !== item.id));
  return { ...drawn, problems: [...problems, ...drawn.problems] };
}

function resolveScenes(stage: Stage, broken: Set<string | undefined>): ResolvedLayer[] {
  const timed: TimedScene[] = [];
  const keep = (id: string, result: { problems: Problem[] }, ok: boolean): void => {
    stage.problems.push(...result.problems);
    if (!ok) drop(stage, id);
  };
  for (const [i, item] of (stage.project.scenes ?? []).entries()) {
    const id = item?.id || String(i);
    if (broken.has(id)) { drop(stage, id); continue; }
    const result = timeOne(stage, item);
    if (result.timed) timed.push(result.timed.template.name === OPENING ? untilTheCut(result.timed, stage.cuts) : result.timed);
    keep(id, result, result.timed !== undefined);
  }
  untangle(timed);

  // Scenes with a region of their own go first, so that "auto" works around them.
  const layers: ResolvedLayer[] = [];
  const fixed = (t: TimedScene): boolean => (t.scene.region ?? "auto") !== "auto";
  for (const one of [...timed.filter(fixed), ...timed.filter((t) => !fixed(t))]) {
    const result = drawOne(stage, one, layers);
    if (result.layer) layers.push(result.layer);
    keep(one.scene.id, result, result.layer !== undefined);
  }
  return layers.sort((a, b) => a.start - b.start);
}

/** Everything a scene says, in the order of its template. */
function textOf({ template, props }: Pick<ResolvedLayer, "template" | "props">): string {
  const read = (specs: PropSpec[], values: Record<string, unknown>): string[] => specs.flatMap(({ name, type, fields = [] }) => {
    const value = values[name];
    if (type === "list") return Array.isArray(value) ? value.flatMap((entry: Record<string, unknown>) => read(fields, entry)) : [];
    return type === "text" && value !== undefined ? [String(value)] : [];
  });
  return read(template.props, props).join(" ");
}

/** One layer per caption group. Call it again after scenes moved: captions make room for them, and leave out what a verbatim scene already shows. */
export function resolveCaptions(stage: Stage, scenes: (Placed & Partial<Pick<ResolvedLayer, "template" | "props">>)[]): { layers: ResolvedLayer[]; problems: Problem[]; dropped: string[] } {
  const { project, timeline, layout, library } = stage;
  const problems: Problem[] = [], dropped: string[] = [];
  if (project.captions === false || timeline.words.length === 0) return { layers: [], problems, dropped };
  const options: CaptionsOptions = project.captions ?? {};
  const { template, problems: missing } = findTemplate(library, options.template ?? DEFAULT_CAPTIONS, "caption", "captions.template");
  if (!template) throw new FleeceError(missing);

  const find = (ref: string, where: string): OutputWord[] => {
    const { words, problem } = timeline.find(ref, where);
    if (problem) problems.push({ ...problem, severity: "warning" });
    return words;
  };
  const key = new Set((options.highlight ?? []).flatMap((ref, i) => find(ref, `captions.highlight.${i}`)));
  const replace = new Map<OutputWord, string>();
  for (const [ref, spelling] of Object.entries(options.replace ?? {})) {
    // A corrected phrase is written once, in the place of its first word. "@w12" used by two clips is two separate words.
    const words = find(ref, `captions.replace.${ref}`);
    const apart = new Set(words.map((w) => w.ref)).size < words.length || words.length === 1;
    words.forEach((word, i) => replace.set(word, i === 0 || apart ? spelling : ""));
  }

  const emojis = new Map<OutputWord, string>();
  for (const [ref, emoji] of Object.entries(options.emojis ?? {})) {
    const word = find(ref, `captions.emojis.${ref}`).at(-1);
    if (word) emojis.set(word, emoji);
  }

  const list = template.props.find((p) => p.name === "words"), usual = usualGroup(template);
  const maxWords = Math.min(options.maxWords ?? usual.maxWords, list?.max ?? Infinity), maxChars = options.maxChars ?? usual.maxChars;
  const words = captionWords(timeline.words, { key, replace, emojis: list?.fields?.some((f) => f.name === "emoji") ? emojis : new Map(), maxChars });
  const verbatim = scenes.flatMap(({ start, end, template, props }) => (template?.verbatim && template.name !== OPENING && props ? [{ start, end, text: textOf({ template, props }) }] : []));
  const shown = withoutTold(groupWords(words, { maxWords, maxChars, fps: timeline.fps, cuts: timeline.cuts, shots: [...stage.cuts, ...stage.leaps].sort((a, b) => a - b) }, timeline.duration), verbatim);
  const typeset = hasParts(template);
  const headline = scenes.find((s) => s.template?.name === OPENING)?.end;
  const places = placeCaptions(shown, layout, stage.faces, scenes, captionPosition(project), stage.leaps, [...(headline === undefined ? [] : [headline]), ...reshaped(stage)]);
  const layers = shown.flatMap((group, i): ResolvedLayer[] => {
    const id = `caption-${i}`, { box, region } = places[i]!;
    const draft = {
      id, start: group.start, end: group.end,
      ...wordsOf(group, typeset ? i : undefined, (w) => Math.min(w.start, group.end - 1 / timeline.fps)),
    };
    const { expanded, problems: own } = expand(stage, template, draft, "captions");
    problems.push(...own);
    if (!expanded || hasErrors(own)) return dropped.push(id), [];
    return [{ ...draft, kind: "caption", template, box, region, colors: {}, expanded }];
  });
  return { layers, problems, dropped };
}

/** The words of a group and when each is said. With `nth`, one of them is set large; words that are large together are one. */
function wordsOf({ words, start }: CaptionGroup, nth: number | undefined, at: (word: { start: number }) => number): Pick<ResolvedLayer, "props" | "anchors"> {
  const large = nth === undefined ? undefined : setType(words, nth);
  const set = words.flatMap((w, i) => {
    const word = { text: w.shown, key: w.key, start: w.start, ...(w.emoji ? { emoji: w.emoji } : {}) };
    if (nth === undefined) return [word];
    if (!large) return [{ ...word, part: "plain" }];
    if (i > large.from && i < large.to) return [];
    if (i !== large.from) return [{ ...word, part: i < large.from ? "lead" : "tail" }];
    const whole = words.slice(large.from, large.to);
    const emoji = whole.findLast((v) => v.emoji)?.emoji;
    return [{ ...word, text: whole.map((v) => v.shown).join(" "), key: whole.some((v) => v.key), part: "main", cut: large.cut, ...(emoji ? { emoji } : {}) }];
  });
  return {
    props: { words: set.map(({ start: _, ...word }) => word) },
    anchors: relative(Object.fromEntries(set.map((w, n) => [`words.${n}`, at(w)])), start),
  };
}

/** A headline leaves with the picture it was set on, once it has been read. The next one is framed for something else. */
function untilTheCut(timed: TimedScene, cuts: number[]): TimedScene {
  const words = textOf({ template: timed.template, props: timed.scene.props }).split(/\s+/).length;
  const cut = cuts.find((t) => t >= timed.start + Math.max(1.5, 0.25 * words) && t < timed.end);
  return cut === undefined || Object.values(timed.landings).some((t) => t >= cut) ? timed : { ...timed, end: cut };
}

function resolveCues(stage: Stage, layers: ResolvedLayer[]): SoundCue[] {
  const { project, timeline, problems } = stage;
  const { sounds = [], sfx = 1 } = project.audio ?? {};
  const cues = sfx === false ? [] : layers.flatMap((layer) => layer.expanded.cues.map((cue) => ({ ...cue, at: layer.start + cue.at, volume: cue.volume * sfx })));
  if (sfx !== false) {
    for (const { start, enter } of stage.media) {
      const heard = ARRIVALS[enter];
      if (heard) cues.push({ sound: heard.sound, at: Math.max(0, start - heard.peak), volume: heard.volume * sfx });
    }
  }
  sounds.forEach((item, i) => {
    const where = `audio.sounds.${i}`;
    const { seconds: at, problem } = timeline.time(item.at, `${where}.at`);
    const file = isSoundFile(item.sound) ? fileProblem(item.sound, stage.mediaRoots) : undefined;
    if (problem) problems.push({ ...problem, severity: "warning" });
    if (file) problems.push(warning(file.code, `${where}.sound`, file.message, file.fix));
    if (at !== undefined && !file) cues.push({ sound: item.sound, at, volume: item.volume ?? 1 });
  });
  return cues.filter((cue) => cue.at < timeline.duration && cue.volume > 0).sort((a, b) => a.at - b.at);
}

function resolveMusic(stage: Stage, probes: Record<string, ProbeInfo>): ResolvedVideo["audio"]["music"] {
  const music = stage.project.audio?.music;
  if (!music) return undefined;
  const file = fileProblem(music.path, stage.mediaRoots);
  if (file) {
    stage.problems.push(warning(file.code, "audio.music.path", `${file.message} The video has no music.`, file.fix));
    return undefined;
  }
  const { path, volume = 0.15, from = 0, duck = true, fadeIn = 0.3, fadeOut = 1 } = music;
  const length = probes[path]?.duration ?? Infinity;
  if (from >= length) {
    stage.problems.push(warning("music-too-short", "audio.music.from", `The music starts at ${seconds(from)}, but the file is only ${seconds(length)} long. The video has no music.`, `Start it before ${seconds(length)}.`));
    return undefined;
  }
  return { path, volume, from, duck, fadeIn, fadeOut };
}

/**
 * Turns a project into exact seconds, boxes and HTML. Scenes and b-roll with errors are left out and listed, unless
 * `strict` is set. Throws a FleeceError with all problems when there is no video to make.
 */
export function resolveProject(input: Project, context: ResolveContext): ResolveResult {
  const stage = createStage(input, context);
  const { project, timeline, problems } = stage;
  const scenes = resolveScenes(stage, new Set(problems.filter((p) => p.severity === "error").map((p) => p.scene)));
  const captions = resolveCaptions(stage, scenes);
  problems.push(...captions.problems);
  stage.dropped.push(...captions.dropped);
  const layers = [...resolveWave(stage, scenes), ...scenes, ...resolveCredits(stage), ...captions.layers];

  const punches = (project.punches ?? []).flatMap((punch, i) => {
    const { seconds: at, problem } = timeline.time(punch.at, `punches.${i}.at`);
    if (problem) problems.push({ ...problem, severity: "warning" });
    // A clip that is cut between sizes goes closer on that word already.
    const framed = at !== undefined && timeline.clips.some((clip) => at >= clip.start && at < clip.end && project.clips[clip.index]!.framing);
    return at === undefined || framed ? [] : [{ at: timeline.snap(at), amount: punch.amount ?? 0.08, hold: punch.hold ?? 0.4 }];
  }).sort((a, b) => a.at - b.at);
  const cues = resolveCues(stage, layers);
  const music = resolveMusic(stage, context.probes);
  if (context.strict && hasErrors(problems)) throw new FleeceError(unique(problems));

  const { width, height } = project.size ?? { width: 1080, height: 1920 };
  const { voice, loudness, truePeak } = { ...WHOLE, ...project.audio };
  return {
    video: {
      width, height, scale: width / DESIGN_WIDTH, fps: timeline.fps, frames: timeline.frames, duration: timeline.duration, theme: stage.theme,
      clips: stage.clips, media: stage.media, punches, layers, words: timeline.words, cues,
      audio: { voice, loudness, truePeak, ...(music ? { music } : {}) },
    },
    problems: unique(problems), dropped: stage.dropped,
  };
}

/** Every caption group would otherwise repeat the same complaint. */
const unique = (problems: Problem[]): Problem[] =>
  [...new Map(problems.map((p) => [`${p.code} ${p.where} ${p.message}`, p])).values()];
