import { extname } from "node:path";
import { FleeceError, type Problem } from "../errors.ts";
import type { Model, ModelReply, ModelRequest, ProbeInfo, Project, Punch, Template } from "../types.ts";
import { nearest } from "../nearest.ts";
import { isLight, type Timeline } from "../project/index.ts";
import { type Library, validateProps } from "../template/index.ts";
import { draftSchema, GAP, type Draft, type Planned, readDraft, settle, toScene } from "./draft.ts";
import { checkFacts, checkLabels, checkQuotes, checkWorth } from "./facts.ts";
import { type Extras, kindOf, type PictureWish, toEmojis, toSounds, toWishes } from "./extras.ts";
import { headlineRead, openWith, saidAtOnce } from "./opening.ts";
import { HOOK, moreText, planSystem, planText, repairText, sceneLimit } from "./prompt.ts";
import { toSubjects } from "./looks.ts";
import { plain } from "./names.ts";
import { pictureCuts, refTo, timelineOf } from "./spoken.ts";

export interface PlanInput {
  /** Sources with words, and clips. Scenes that are already in it are replaced. */
  project: Project;
  library: Library;
  /** What the video is about, and anything the transcript cannot tell. */
  context?: string;
  /** Contact sheets of the cut, uncropped. */
  frames?: string[];
  /** Which moment of the video each picture on them shows, in the order of their numbers. The model then says what the crop has to show there. */
  moments?: number[];
  /** The opening, if it is already written: it is shown word for word. "" is a video without one. Left out, the model writes it. */
  headline?: string;
  /** How it should feel, for example "calm and factual". */
  style?: string;
  /** What else to ask for. */
  extras?: Extras;
  /** Exact file lengths. Without them the last word marks the end. */
  probes?: Record<string, ProbeInfo>;
  signal?: AbortSignal;
}

export interface Usage { calls: number; inputTokens: number; outputTokens: number; costUsd?: number }
export interface PlanResult { project: Project; problems: Problem[]; /** Scenes that were left out, by id. The reasons are in `problems`. */ dropped: string[]; /** Photos to look for, when they were asked for. */ pictures: PictureWish[]; /** What the model takes the footage for, and how many pictures it asked for. */ footage?: { kind: string; asked: number }; /** The first sentence opens the video better than the headline that was passed in, so that is left out. */ opensWithSpeech?: boolean; usage: Usage }

const isOpening = (template: Template): boolean => template.name.startsWith("hook");
const isHook = (scene: Planned): boolean => isOpening(scene.template);

/** Asks the model for scenes, checks them, has it repair what is wrong once, and leaves out what is still wrong. The result can always be rendered. */
export async function planVideo(input: PlanInput, model: Model): Promise<PlanResult> {
  const { library, signal } = input;
  const project: Project = { ...input.project, scenes: [] };
  const usage: Usage = { calls: 0, inputTokens: 0, outputTokens: 0 };
  const stop = (problems: Problem[]): PlanResult => ({ project, problems, dropped: [], pictures: [], usage });

  const timeline = timelineOf(project, input.probes);
  if (timeline.problems.some((p) => p.severity === "error")) return stop(timeline.problems);
  if (timeline.words.length === 0) {
    return stop([{ code: "no-words", severity: "warning", where: "sources", message: "No spoken words are in this video, so there is nothing to time scenes to.", fix: "Transcribe the source and pass its words, or write the scenes yourself with times in seconds." }]);
  }
  const headline = input.headline?.trim() ?? "", said = headline !== "" && saidAtOnce(headline, timeline);
  const templates = library.list("scene").filter((t) => modelCanFill(t) && (input.headline === undefined || !isOpening(t)));
  if (templates.length === 0) return stop([{ code: "no-templates", severity: "error", where: "library", message: "The library has no scene templates to choose from.", fix: "Load the built-in library with loadLibrary()." }]);

  // What was chosen already is not asked again.
  const beside = input.extras?.beside ?? [], extrasAsked = beside.length > 0 ? { ...input.extras, pictures: false, recording: undefined } : input.extras ?? {};
  const questions = { subjects: (input.moments ?? []).length > 0, headline: headline !== "", extras: extrasAsked };
  const text = planText({ timeline, project, moments: input.moments ?? [], headline, context: input.context, style: input.style, hasHook: templates.some(isOpening), extras: questions.extras });
  const request: Omit<ModelRequest, "step" | "text"> = {
    system: planSystem({ ...library, list: (kind) => (kind === "scene" ? templates : []) }, questions),
    schema: draftSchema(templates, questions),
    ...(input.frames?.length ? { images: input.frames.map(toImage) } : {}),
  };
  const ask = async (step: string, prompt: string): Promise<ModelReply["json"]> => {
    const reply = await model({ ...request, step, text: prompt }, signal).catch((error: unknown) => {
      signal?.throwIfAborted();
      if (error instanceof FleeceError) throw error;
      throw new FleeceError({ code: "model-failed", severity: "error", where: `model.${step}`, message: `The model call failed: ${error instanceof Error ? error.message : String(error)}`, fix: "Check the model adapter, then run it again." });
    });
    signal?.throwIfAborted();
    usage.calls++;
    usage.inputTokens += reply.usage?.inputTokens ?? 0;
    usage.outputTokens += reply.usage?.outputTokens ?? 0;
    if (reply.usage?.costUsd !== undefined) usage.costUsd = (usage.costUsd ?? 0) + reply.usage.costUsd;
    return reply.json;
  };
  const assess = (json: unknown) => {
    const draft = readDraft(json, 3 * sceneLimit(timeline.duration));
    const corrected = correct(draft, timeline, project);
    return { draft, corrected, ...judge(draft, headline && !said ? openWith(headline, draft.headline_key, timeline, library) : undefined, timeline, corrected, library) };
  };

  let best: ReturnType<typeof assess>;
  try {
    const answer = await ask("plan", text);
    best = assess(answer);
    if (best.complaints.length > 0) {
      try {
        const repaired = assess(await ask("repair", repairText(text, answer, best.complaints)));
        if (repaired.kept.length >= best.kept.length) best = repaired;
      } catch (error) {
        // The first plan still stands, without its faulty scenes.
        if (!(error instanceof FleeceError)) throw error;
      }
    }
    const bare = input.extras?.still && extrasAsked.pictures ? bareStretches(toWishes(best.draft.extras.pictures, timeline, [], "still", 0), timeline) : [];
    if (bare.length > 0) {
      try {
        const more = readDraft(await ask("more", moreText(text, answer, bare)), 3 * sceneLimit(timeline.duration)).extras.pictures;
        // Only the pictures: the rest of the plan was checked already.
        if (more.length > best.draft.extras.pictures.length) best.draft.extras.pictures = more;
      } catch (error) {
        if (!(error instanceof FleeceError)) throw error;
      }
    }
  } catch (error) {
    if (!(error instanceof FleeceError)) throw error;
    // The headline does not need the model.
    if (!headline) return stop(error.problems);
    best = assess({});
    best.problems.push(...error.problems);
  }

  const { extras } = best.draft, sounds = input.extras?.sounds ? toSounds(extras.sounds, timeline) : [], emojis = input.extras?.emojis ? toEmojis(extras.emojis, timeline) : {};
  const kind = input.extras?.still ? "still" : kindOf(extras.footage, timeline.duration, pictureCuts(timeline, project).length);
  // Where the picture is what the words are about, a list only repeats the captions on top of it.
  if (input.extras?.pictures && (kind === "showing" || kind === "action")) {
    const lists = best.kept.filter((s) => s.template.name === "steps").map((s) => s.item.id);
    best.kept = best.kept.filter((s) => !lists.includes(s.item.id));
    best.dropped.push(...lists);
  }
  // The headline leaves for a photo; everything else has the screen to itself. Moments over a view that says nothing go on underneath.
  const taken = best.kept.filter((s) => !isHook(s));
  // A view that says nothing from the first second on is no opening either, and nor is the cover of a podcast: the headline can stand on a moment.
  const read = best.kept.some(isHook) ? headlineRead(headline) : undefined;
  const pictures = beside.length > 0 ? toWishes(beside.map((b) => ({ ...b, named: true, search: [], articles: [] })), timeline, [], "beside", beside[0]!.start_word <= 1 ? 0 : read, true) : input.extras?.pictures ? toWishes(extras.pictures, timeline, taken, kind, kind === "still" ? 0 : read) : [];
  const { corrected } = best, subjects = toSubjects(best.draft.subjects, input.moments ?? [], timeline);
  return {
    project: {
      ...corrected, scenes: best.kept.map((s) => s.item), ...withEmojis(accents(best.draft, timeline, corrected), corrected, emojis),
      ...(sounds.length > 0 ? { audio: { ...corrected.audio, sounds: [...(corrected.audio?.sounds ?? []), ...sounds] } } : {}),
      sources: Object.fromEntries(Object.entries(corrected.sources).map(([name, source]) => [name, subjects[name] ? { ...source, subjects: subjects[name] } : source])),
    },
    // The faulty scenes are gone, so nothing here stops the video any more.
    problems: best.problems.map((p) => ({ ...p, severity: "warning" })),
    dropped: best.dropped, pictures, ...(beside.length > 0 ? { footage: { kind: "beside", asked: beside.length } } : input.extras?.pictures ? { footage: { kind: extras.footage, asked: extras.pictures.length } } : {}), ...(said ? { opensWithSpeech: true } : {}), usage,
  };
}

/** So long nothing may change in a video of one still picture. */
const BARE = 3.6;
function bareStretches(pictures: { from: number; to: number }[], { words, duration }: Timeline): { from: number; to: number; words: string }[] {
  const bare: { from: number; to: number; words: string }[] = [];
  let at = 0;
  for (const { from: start, to: end } of [...pictures, { from: duration, to: duration }]) {
    if (start - at > BARE) {
      const inside = words.map((w, i) => ({ ...w, i })).filter((w) => w.start >= at && w.start < start);
      if (inside.length > 3) bare.push({ from: inside[0]!.i, to: inside.at(-1)!.i, words: inside.map((w) => w.text).join(" ") });
    }
    at = Math.max(at, end);
  }
  return bare;
}

/** Pictures have to come from somewhere, and lists inside lists do not fit the flat draft. */
const modelCanFill = ({ name, props }: Template): boolean =>
  name !== "credit" && name !== "wave" && !props.some((p) => (p.required && p.type === "image") || p.fields?.some((f) => f.required && (f.type === "list" || f.type === "image")));

const toImage = (path: string) => ({ path, mediaType: extname(path).toLowerCase() === ".png" ? "image/png" as const : "image/jpeg" as const });

/** Checks a draft and removes scenes until what is left has no errors. `complaints` are for the model, `problems` for people. */
function judge(draft: Draft, opening: Planned | undefined, timeline: Timeline, project: Project, library: Library) {
  const complaints: string[] = [], problems: Problem[] = [], dropped: string[] = [];
  const planned: Planned[] = opening ? [opening] : [];
  draft.scenes.forEach((scene, index) => {
    const result = toScene(scene, index, timeline, library);
    if (typeof result !== "string") return planned.push(result);
    const id = `scene ${index}`;
    complaints.push(`scenes[${index}]: ${result}.`);
    dropped.push(id);
    problems.push({ code: "plan-unusable", severity: "error", where: id, message: `The model's ${id} was left out: ${result}.`, fix: "Run the plan again, or add the scene by hand." });
  });

  let kept = settle(planned, timeline, project);
  for (let round = 0; ; round++) {
    const found = checkScenes(kept, timeline, project, library);
    if (round === 0) {
      complaints.push(...found.filter((p) => p.severity === "error").map((p) => `scenes[${kept.find((s) => s.item.id === p.scene)?.index}] (${p.where}): ${p.message} ${p.fix}`));
    }
    const fatal = found.find((p) => p.severity === "error");
    if (!fatal) return { kept, problems: [...problems, ...found], dropped, complaints };
    problems.push(fatal);
    dropped.push(fatal.scene ?? "");
    // Without it, its neighbours may have more time. Ids stay as they were reported.
    const ids = new Map(kept.map((s) => [s.index, s.item.id]));
    kept = settle(kept.filter((s) => s.item.id !== fatal.scene), timeline, project).map((s) => ({ ...s, item: { ...s.item, id: ids.get(s.index) ?? s.item.id } }));
  }
}

/** Seconds after which the same kind of scene is an answer to the last one and not more of the same. */
const FORGOTTEN = 4;
/** Seconds a scene of several parts may show only the first of them. */
const PATIENCE = 3.2;

function checkScenes(scenes: Planned[], timeline: Timeline, project: Project, library: Library): Problem[] {
  const limit = sceneLimit(timeline.duration);
  const own = scenes.flatMap((scene, i): Problem[] => {
    const { item, template, start, end, landed } = scene, before = scenes[i - 1];
    const where = `scenes.${item.id}`;
    const problem = (code: string, message: string, fix: string): Problem => ({ code, severity: "error", where, scene: item.id, message, fix });
    const found = validateProps(template, item.props, where, item.id);
    if (!isHook(scene) && start < HOOK - 0.15) found.push(problem("plan-over-hook", `It starts at ${start.toFixed(1)}s, but the first ${HOOK}s belong to the opening.`, `Start it at a word after ${HOOK}s, or remove it.`));
    if (isHook(scene) && start > 1) found.push(problem("plan-late-hook", `A hook that starts at ${start.toFixed(1)}s opens nothing.`, "Start it at word 0, or remove it."));
    if (end - start < template.min - 0.01) found.push(problem("plan-too-short", `It is on screen for ${(end - start).toFixed(1)}s; ${template.id} needs at least ${template.min}s.`, "Start it at an earlier word, or remove the scene next to it."));
    if (scene.waits > PATIENCE) found.push(problem("plan-half-empty", `Its second part lands ${scene.waits.toFixed(1)}s after the first, and it stands there half empty until then.`, "Land both parts on words close together, or use a template that shows one thing."));
    if (landed > end - 0.3) found.push(problem("plan-lands-late", `Its last part lands at ${landed.toFixed(1)}s, when the scene is already ending (${end.toFixed(1)}s; ${template.id} can stay ${template.max}s at most).`, "Start and end later, or show fewer entries."));
    if (before && start - before.end < GAP - 0.05) found.push(problem("plan-crowded", `It starts ${Math.max(0, start - before.end).toFixed(1)}s after ${before.item.id}; the footage needs ${GAP}s in between.`, "Move it, or keep only the stronger of the two."));
    if (before && before.template.name === template.name && start - before.end < FORGOTTEN) found.push(problem("plan-repeats", `${template.name} is used twice in a row.`, "Use another template that fits this moment, or remove the weaker one."));
    if (i >= limit) found.push(problem("plan-too-many", `${scenes.length} scenes are too many for ${timeline.duration.toFixed(0)}s of video.`, `Keep the ${limit} strongest.`));
    return found;
  });
  const shown = { ...project, scenes: scenes.map((s) => s.item) };
  return [...own, ...checkFacts(shown, library), ...checkQuotes(shown, library), ...checkLabels(shown, library), ...checkWorth(shown, library)];
}

/** Misheard names, put right in the captions. A model that rewrites what was said is not listened to: a correction has to sound like the word. */
function correct({ spelling }: Draft, { words }: Timeline, project: Project): Project {
  if (project.captions === false) return project;
  const replace = Object.fromEntries(spelling.flatMap(({ word, text }) => {
    const said = words[word];
    if (!said || plain(text) === plain(said.text) || !nearest(plain(text), [plain(said.text)])) return [];
    return [[said.ref, text]];
  }));
  return Object.keys(replace).length === 0 ? project : { ...project, captions: { ...project.captions, replace: { ...replace, ...project.captions?.replace } } };
}

const withEmojis = <T extends Pick<Project, "captions">>(changed: T, { captions }: Project, emojis: Record<string, string>): T =>
  captions === false || Object.keys(emojis).length === 0 ? changed : { ...changed, captions: { ...(changed.captions ?? captions), emojis } };

/** Coloured caption words and small zooms, unless the project already has its own. */
function accents({ key_words, punches }: Draft, timeline: Timeline, project: Project): Pick<Project, "captions" | "punches"> {
  const { words, duration } = timeline;
  const refs = (indexes: number[]) => [...new Set(indexes)].sort((a, b) => a - b).flatMap((i) => words[i] ?? []);
  const highlight = [...new Set(refs(key_words).filter((w) => !isLight(w.text)).map((w) => w.ref))].slice(0, Math.ceil(words.length / 10));
  const zooms: Punch[] = [];
  let last = -Infinity;
  for (const word of refs(punches)) {
    if (word.start - last < 2.5 || zooms.length >= Math.ceil(duration / 5)) continue;
    zooms.push({ at: refTo(word, words) });
    last = word.start;
  }
  return {
    ...(project.captions !== false && !project.captions?.highlight && highlight.length > 0 ? { captions: { ...project.captions, highlight } } : {}),
    ...(project.punches || zooms.length === 0 ? {} : { punches: zooms }),
  };
}
