import { readFile, writeFile } from "node:fs/promises";
import { dirname, extname, resolve } from "node:path";
import { anthropicModel, chatModel, commandModel, pickPictures, tighten as cutWords, type ChatOptions, type Extras, type PictureSearch, type SpokenWord } from "../director/index.ts";
import { createFleece, type Fleece, type Report } from "../engine/engine.ts";
import { FleeceError, type Problem } from "../errors.ts";
import { PRESETS, type OutputLogo } from "../media/index.ts";
import { suggest } from "../nearest.ts";
import type { Model } from "../types.ts";
import { usageProblem, type Command, type Values } from "./command.ts";

const DEFAULT_MODEL = "claude-opus-5-6";

const EFFORTS = ["none", "minimal", "low", "medium", "high"] as const;

const strict = { type: "boolean", help: "Fail on any error instead of leaving the scene out." } as const;
const output = (help: string) => ({ type: "string", short: "o", help }) as const;
const limits = {
  "media-root": { type: "string", multiple: true, help: "Folder that files may come from. Repeat it for more. Default: the folder of the video." },
  "max-duration": { type: "string", help: "Seconds the video may have, default 900." },
} as const;
const modelOptions = {
  model: { type: "string", help: `A Claude model with ANTHROPIC_API_KEY set, default ${DEFAULT_MODEL}. Or "maker/model" with OPENROUTER_API_KEY set, like openai/gpt-6-luna.` },
  "model-url": { type: "string", help: "Another provider with a Chat Completions API, like https://api.openai.com/v1. Its key comes from FLEECE_MODEL_KEY." },
  effort: { type: "string", help: `How long a model from there thinks: ${EFFORTS.join(", ")}.` },
  "max-tokens": { type: "string", help: "Tokens one answer may have, thinking included. Limits what a call can cost. Default 16000." },
  "model-timeout": { type: "string", help: "Seconds one call may take, default 280." },
  "model-command": { type: "string", help: "Use another model: a program that reads the request as JSON on stdin and prints the answer as JSON." },
  context: { type: "string", help: "What the video is about, and anything the transcript cannot tell." },
} as const;

/** video.html becomes video.mp4, next to it. */
const beside = (path: string, ending: string): string => path.slice(0, path.length - extname(path).length) + ending;
const text = (value: Values[string]): string | undefined => (typeof value === "string" ? value : undefined);

export function number(values: Values, name: string, most = Infinity): number | undefined {
  const value = values[name];
  if (value === undefined) return undefined;
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < 0) throw new FleeceError(usageProblem(`--${name} ${String(value)} is not a number.`, `Write a number, like --${name} 2.`));
  if (parsed > most) throw new FleeceError(usageProblem(`--${name} ${String(value)} is too high.`, `Write a number from 0 to ${most}.`));
  return parsed;
}
const limitsOf = (values: Values) => ({ mediaRoots: values["media-root"] as string[] | undefined, maxDuration: number(values, "max-duration") });

function presetOf(values: Values) {
  const name = text(values.preset);
  const preset = PRESETS.find((p) => p === name);
  if (name && !preset) throw new FleeceError(usageProblem(`x264 has no preset "${name}".`, suggest(name, PRESETS)));
  return preset;
}

function logoOf(values: Values): OutputLogo | undefined {
  const path = text(values.logo), at = text(values["logo-at"]), cycle = text(values["logo-cycle"]);
  if (!path && !at && !cycle) return undefined;
  const pair = /^\d+,\d+$/;
  if (!path || !at || !pair.test(at) || (cycle && !pair.test(cycle))) {
    throw new FleeceError(usageProblem("Incomplete logo settings.", "Use --logo mark.png --logo-at X,Y and optionally --logo-cycle SHOW,HIDE."));
  }
  const [x, y] = at.split(",").map(Number);
  const [show, hide] = cycle?.split(",").map(Number) ?? [];
  return { path: resolve(path), x: x!, y: y!, ...(cycle ? { cycle: { show: show!, hide: hide! } } : {}) };
}

const times = (value: string): number[] => value.split(/[,\s]+/).filter(Boolean).map((part) => {
  const seconds = Number(part.replace(/s$/, ""));
  if (!Number.isFinite(seconds) || seconds < 0) throw new FleeceError(usageProblem(`"${part}" is not a time in seconds.`, "Write seconds separated by commas, like --at 1.5,4,9.2."));
  return seconds;
});

export async function withFleece<T>(options: Parameters<typeof createFleece>[0], use: (fleece: Fleece) => Promise<T>): Promise<T> {
  const fleece = await createFleece(options);
  try {
    return await use(fleece);
  } finally {
    await fleece.close();
  }
}

const count = (n: number, one: string): string => `${n} ${one}${n === 1 ? "" : "s"}`;
const summary = ({ duration, dropped, problems }: Report): string => {
  const errors = problems.filter((p) => p.severity === "error").length;
  return `${duration.toFixed(2)} s, ${count(errors, "error")}, ${count(problems.length - errors, "warning")}${dropped.length > 0 ? `, left out: ${dropped.join(", ")}` : ""}`;
};

function chooseModel(values: Values): Model {
  const command = text(values["model-command"])?.trim().split(/\s+/);
  if (command) return commandModel(command[0]!, command.slice(1));
  const model = text(values.model) ?? DEFAULT_MODEL, baseUrl = text(values["model-url"]);
  const asked = text(values.effort), effort: ChatOptions["effort"] = EFFORTS.find((e) => e === asked);
  if (asked && !effort) throw new FleeceError(usageProblem(`There is no effort "${asked}".`, suggest(asked, EFFORTS)));
  const variable = baseUrl ? "FLEECE_MODEL_KEY" : model.includes("/") ? "OPENROUTER_API_KEY" : "ANTHROPIC_API_KEY", apiKey = process.env[variable];
  if (!apiKey) {
    throw new FleeceError({ code: "no-model", severity: "error", where: variable, message: `No model can be asked: ${variable} is not set.`, fix: `Set ${variable}, or pass --model-command with a program that asks another model.` });
  }
  const seconds = number(values, "model-timeout"), limits = { maxTokens: number(values, "max-tokens"), ...(seconds ? { timeoutMs: seconds * 1000 } : {}) };
  return variable === "ANTHROPIC_API_KEY" ? anthropicModel({ apiKey, model, ...limits }) : chatModel({ apiKey, model, baseUrl, effort, ...limits });
}

export const check: Command = {
  usage: "<video.html>", summary: "Find problems without rendering.", arity: [1, 1],
  options: { fast: { type: "boolean", help: "Skip the look at the layout in Chrome." }, ...limits },
  examples: ["fleece check video.html", "fleece check video.html --json"],
  run: ([video], values, signal) => withFleece({ concurrency: 1, ...limitsOf(values) }, async (fleece) => {
    const { ok, ...report } = await fleece.check(video!, { layout: !values.fast, signal });
    return { data: report, text: `${ok ? "Ready to render" : "Not right yet"}: ${summary(report)}`, problems: report.problems, failed: !ok };
  }),
};

export const preview: Command = {
  usage: "<video.html>", summary: "One contact sheet of finished frames.", arity: [1, 1],
  options: {
    out: output("Where to put the sheet. Default: next to the video, as .preview.jpg."),
    at: { type: "string", help: "Seconds to show, like 1.5,4,9.2. Default: every scene, and moments in between." },
    frames: { type: "string", help: "Also keep the frames in full size in this folder." },
    strict, ...limits,
  },
  examples: ["fleece preview video.html", "fleece preview video.html --at 1.5,4,9.2 --frames frames/"],
  run: ([video], values, signal) => withFleece({ concurrency: 1, ...limitsOf(values) }, async (fleece) => {
    const at = text(values.at), framesDir = text(values.frames);
    const result = await fleece.preview(video!, text(values.out) ?? beside(video!, ".preview.jpg"), {
      signal, strict: !!values.strict, ...(at ? { at: times(at) } : {}), ...(framesDir ? { framesDir } : {}),
    });
    return { data: { ...result }, text: `${result.out}: ${count(result.moments.length, "frame")} of ${summary(result)}`, problems: result.problems, failed: false };
  }),
};

export const render: Command = {
  usage: "<video.html>", summary: "Make the video. Scenes with errors are left out and reported.", arity: [1, 1],
  options: {
    out: output("Where to put the video. Default: next to the project, as .mp4."),
    logo: { type: "string", help: "PNG drawn above the graphics at its own size, with --logo-at." },
    "logo-at": { type: "string", help: "Top left of the logo in output pixels, X,Y." },
    "logo-cycle": { type: "string", help: "Repeat SHOW,HIDE in whole seconds, starting visible. Default: always visible." },
    strict,
    crf: { type: "string", help: "x264 quality, default 17. Lower is better and larger." },
    preset: { type: "string", help: `x264 preset: ${PRESETS.join(", ")}. The default favors lower CPU use over smaller files.` },
    concurrency: { type: "string", help: "Chrome processes. Default: half the processor threads, at most 4." },
    threads: { type: "string", help: "FFmpeg thread budget. Up to 1080p the default splits it 2:1:1 across decoding, filters and encoding. Default 4 or as many as there are." },
    timeout: { type: "string", help: "Seconds that drawing and encoding may each take, default 600." },
    ...limits,
  },
  examples: ["fleece render video.html -o final.mp4", "fleece render project.json --strict --json"],
  run: ([video], values, signal) => {
    const crf = number(values, "crf", 51), timeout = number(values, "timeout"), preset = presetOf(values), logo = logoOf(values);
    return withFleece({ concurrency: number(values, "concurrency"), threads: number(values, "threads"), ...limitsOf(values) }, async (fleece) => {
      const result = await fleece.render(video!, text(values.out) ?? beside(video!, ".mp4"), {
        signal, strict: !!values.strict, crf, preset, logo, ...(timeout ? { timeoutMs: timeout * 1000 } : {}),
        ...(process.stderr.isTTY ? { onProgress: ({ stage, progress }) => process.stderr.write(progress < 1 ? `\r${stage} ${Math.round(progress * 100)}%  ` : "\r\x1b[K") } : {}),
      });
      return { data: { ...result }, text: `${result.out}: ${summary(result)}, made in ${(result.timings.total / 1000).toFixed(1)} s`, problems: result.problems, failed: false };
    });
  },
};

export const plan: Command = {
  usage: "<video.html>", summary: "Have a model choose and time the scenes.", arity: [1, 1],
  options: { out: output("Where to put the planned project. Default: next to the video, as .planned.json."), style: { type: "string", help: 'How it should feel, like "calm and factual".' }, headline: { type: "string", empty: true, help: 'The opening, word for word. Pass "" for none. Default: the model writes it.' }, pictures: { type: "boolean", help: "Also ask which photos to look for. They are in the answer as `pictures`." }, still: { type: "boolean", help: "The footage is one picture that never changes: with --pictures, ask for many more of them." }, recording: { type: "string", help: "A JSON list of pictures: other moments of the same recording, which the plan may use. Their numbers are in `pictures[].moments`." }, beside: { type: "string", help: "A JSON list of moments that were chosen already, because the footage does not show what is said. The model is not asked for pictures then." }, emojis: { type: "boolean", help: "Also ask for emojis in the captions." }, sounds: { type: "boolean", help: "Also ask for sounds on words." }, ...modelOptions, ...limits },
  examples: ["fleece plan video.html -o planned.json", "fleece plan video.html --model openai/gpt-6-luna --effort medium --max-tokens 9000", 'fleece plan video.html --model-command "python ask.py"'],
  async run([video], values, signal) {
    const model = chooseModel(values), recording = text(values.recording) === undefined ? [] : await readMoments(text(values.recording)!);
    return withFleece(limitsOf(values), async (fleece) => {
      const chosen = text(values.beside) === undefined ? [] : await readBeside(text(values.beside)!);
      const extras = { pictures: !!values.pictures, ...(chosen.length > 0 ? { beside: chosen } : {}), still: !!values.still, emojis: !!values.emojis, sounds: !!values.sounds };
      const { project, problems, dropped, pictures, footage, opensWithSpeech = false, usage } = await fleece.plan(video!, model, { signal, extras, recording, context: text(values.context), style: text(values.style), ...(text(values.headline) === undefined ? {} : { headline: text(values.headline) }) });
      const out = text(values.out) ?? beside(video!, ".planned.json");
      await writeFile(out, `${JSON.stringify(project, null, 1)}\n`);
      const scenes = (project.scenes ?? []).map((s) => `  ${s.id} (${s.template}) from ${s.start} to ${s.end}: ${JSON.stringify(s.props)}`);
      return { data: { out, scenes: project.scenes, dropped, pictures, footage, opensWithSpeech, usage }, text: [`${out}: ${count(scenes.length, "scene")}`, ...scenes, ...pictures.map((p) => `  ${p.id} from ${p.start} to ${p.end}: ${p.shows} (${p.search.join(" / ")})`)].join("\n"), problems };
    });
  },
};

export const pick: Command = {
  usage: "<pictures.json>", summary: "Have a model choose among photos that were found.", arity: [1, 1],
  options: { still: { type: "boolean", help: "The video is one picture that never changes, so a thing out of the world of the words will do." }, ...modelOptions },
  examples: ["fleece pick pictures.json --json", "fleece pick pictures.json --model openai/gpt-6-luna"],
  async run([file], values, signal) {
    const model = chooseModel(values);
    const { picked, usage } = await pickPictures({ pictures: await readSearches(file!), signal, still: !!values.still, context: text(values.context) }, model);
    return { data: { picked, usage }, text: picked.map((p) => `${p.id}: photo ${p.index + 1}`).join("\n") || "None of them is right." };
  },
};

export const tighten: Command = {
  usage: "<words.json>", summary: "Have a model say which words an editor would cut.", arity: [1, 1],
  options: { title: { type: "string", help: "What the clip promises." }, ...modelOptions },
  examples: ["fleece tighten words.json --json", 'fleece tighten words.json --title "Why eggs go dry" --model openai/gpt-6-luna'],
  async run([file], values, signal) {
    const model = chooseModel(values), words = await readSpoken(file!);
    const { cuts, removed, usage } = await cutWords({ words, title: text(values.title), context: text(values.context), signal }, model);
    const said = ({ from, to }: { from: number; to: number }): string => words.slice(from, to + 1).map((w) => w.text.trim()).join(" ");
    return { data: { cuts, removed, usage }, text: cuts.map((cut) => `${words[cut.from]!.start.toFixed(2)} s: ${said(cut)}`).join("\n") || "Nothing to cut." };
  },
};

/** `[{ "text": "Never", "start": 0.2, "end": 0.5 }]`, in seconds and in order. */
async function readSpoken(file: string): Promise<SpokenWord[]> {
  const wrong = new FleeceError(usageProblem(`${file} is not a list of words.`, 'Write [{ "text": "Never", "start": 0.2, "end": 0.5 }].'));
  let list: unknown;
  try { list = JSON.parse(await readFile(file, "utf8")); } catch { throw wrong; }
  const good = (w: SpokenWord | null): boolean => typeof w?.text === "string" && Number.isFinite(w.start) && Number.isFinite(w.end) && w.end >= w.start;
  if (!Array.isArray(list) || !list.every(good)) throw wrong;
  return list as SpokenWord[];
}

/** `["1.jpg", "2.jpg"]`, with paths next to the file. */
async function readMoments(file: string): Promise<string[]> {
  const wrong = new FleeceError(usageProblem(`${file} is not a list of pictures.`, 'Write ["moment1.jpg", "moment2.jpg"].'));
  let list: unknown;
  try { list = JSON.parse(await readFile(file, "utf8")); } catch { throw wrong; }
  if (!Array.isArray(list) || list.length > 60 || !list.every((path) => typeof path === "string")) throw wrong;
  return (list as string[]).map((path) => resolve(dirname(file), path));
}

/** `[{ "start_word": 12, "end_word": 19, "shows": "the kitchen", "moments": [7] }]` */
async function readBeside(file: string): Promise<NonNullable<Extras["beside"]>> {
  const wrong = new FleeceError(usageProblem(`${file} is not a list of chosen moments.`, 'Write [{ "start_word": 12, "end_word": 19, "shows": "the kitchen", "moments": [7] }].'));
  let list: unknown;
  try { list = JSON.parse(await readFile(file, "utf8")); } catch { throw wrong; }
  const whole = (n: unknown): boolean => Number.isInteger(n) && (n as number) >= 0;
  const good = (b: Partial<Record<string, unknown>> | null): boolean =>
    whole(b?.start_word) && whole(b?.end_word) && typeof b?.shows === "string" && Array.isArray(b.moments) && b.moments.length > 0 && b.moments.every(whole);
  if (!Array.isArray(list) || list.length > 60 || !list.every(good)) throw wrong;
  return list as NonNullable<Extras["beside"]>;
}

/** `[{ "id": "photo1", "shows": "a grizzly bear", "found": [{ "path": "a.jpg", "title": "Bear" }] }]`, with paths next to the file. */
async function readSearches(file: string): Promise<PictureSearch[]> {
  const wrong = new FleeceError(usageProblem(`${file} is not a list of pictures.`, 'Write [{ "id": "photo1", "shows": "a grizzly bear", "found": [{ "path": "bear.jpg", "title": "Grizzly" }] }].'));
  let list: unknown;
  try { list = JSON.parse(await readFile(file, "utf8")); } catch { throw wrong; }
  const good = (p: PictureSearch | null): boolean => typeof p?.id === "string" && typeof p.shows === "string" && Array.isArray(p.found) && p.found.every((f) => typeof f?.path === "string");
  if (!Array.isArray(list) || !list.every(good)) throw wrong;
  return (list as PictureSearch[]).map((p) => ({ ...p, found: p.found.map((f) => ({ ...f, path: resolve(dirname(file), f.path) })) }));
}

export const review: Command = {
  usage: "<video.html>", summary: "Have a model look at the finished frames.", arity: [1, 1],
  options: modelOptions,
  examples: ["fleece review video.html", "fleece review planned.json --json"],
  run: ([video], values, signal) => {
    const model = chooseModel(values);
    return withFleece({}, async (fleece) => {
      const { score, defects, usage } = await fleece.review(video!, model, { signal, context: text(values.context) });
      const problems = defects.map((d): Problem => ({
        code: d.kind, severity: "warning", where: `${d.time.toFixed(1)} s${d.scene ? ` (scenes.${d.scene})` : ""}`, message: d.what, fix: d.fix, ...(d.scene ? { scene: d.scene } : {}),
      }));
      return { data: { score, defects, usage }, text: `${score} out of 10, ${count(defects.length, "defect")}`, problems };
    });
  },
};
