import { FleeceError } from "../errors.ts";
import type { Model, ProbeInfo, Project } from "../types.ts";
import { findNumbers, spokenNumbers } from "./numbers.ts";
import { timelineOf } from "./spoken.ts";

export interface ReviewInput {
  /** The project that was rendered. Its words and scenes tell the model what is supposed to be there. */
  project: Project;
  /** Contact sheets of the finished video, with times on the frames. */
  frames: string[];
  context?: string;
  probes?: Record<string, ProbeInfo>;
  signal?: AbortSignal;
}

export interface Defect {
  /** Seconds in the finished video. */
  time: number;
  kind: typeof KINDS[number];
  severity: "major" | "minor";
  what: string;
  fix: string;
  /** The scene it is about, if it is about one. */
  scene?: string;
}

export interface ReviewResult { /** 0 to 10. */ score: number; defects: Defect[]; usage: { inputTokens: number; outputTokens: number; costUsd?: number } }

const KINDS = ["covers-subject", "cut-off", "overlap", "unreadable", "empty", "framing", "wrong-fact", "pointless", "timing", "other"] as const;

const SYSTEM = `You are the last pair of eyes before a short vertical video is published. You see frames of the finished video in order, each with its time, and you get the transcript and the list of graphics that were added.

Report what a viewer would notice and mind:
- covers-subject: a graphic or caption over a face, or over the thing being shown
- cut-off: text or a graphic that runs out of the frame or out of its box
- overlap: two texts, or a text and a graphic, on top of each other
- unreadable: too small, or no contrast with what is behind it
- empty: a card, bubble or slot with nothing in it, or a picture that failed to load
- framing: the thing the words point at ("this", "look at that"), or the person who is talking, is nowhere in the frame or cut in half by its edge for longer than a moment
- wrong-fact: a graphic that contradicts the transcript
- pointless: a graphic that has nothing to do with what is being said at that time, or only repeats it word for word
- timing: a graphic that gives away the answer before it is spoken, or stays long after the topic has changed

These are correct. Do not report them:
- Spellings, names, numbers and odd phrases that are in the transcript. The transcript is right, also when it looks like a mistake to you. "$1.5M" and "one point five million" are the same.
- Something caught in the middle of its animation: fading or sliding in, a number still counting up, a bar still growing, a word half typed. Frames are single moments. It is only a defect when the next frame of the same graphic still looks that way.
- Captions that show a few words at a time, stop in the middle of a sentence, colour a word, or are absent while nobody speaks or while a graphic shows the same words.
- Text and logos that belong to the original footage, and a vertical crop that shows less than the wide original, as long as what the words are about is in it.
- Your taste. Do not ask for more graphics, other colours or another style.

Look at each frame before you write. Report a defect once, at the first time it is visible, and say what is visible there, not what might be. If you are not sure that it is there, leave it out. An empty list is a good answer.

score is 0 to 10 for how professional the edit looks: 9 or 10 could go out from a top channel as it is, 7 or 8 has small flaws, 5 or 6 has flaws viewers will notice, below 5 should not be published. One major defect keeps it at 6 or below.`;

const text = { type: "string" };
const SCHEMA = {
  type: "object", additionalProperties: false, required: ["defects", "score"],
  properties: {
    defects: {
      type: "array",
      items: {
        type: "object", additionalProperties: false, required: ["time", "kind", "severity", "what", "shown", "fix", "scene"],
        properties: {
          time: { type: "number", description: "Seconds, as written on the frame." },
          kind: { type: "string", enum: [...KINDS] },
          severity: { type: "string", enum: ["major", "minor"] },
          what: { ...text, description: "What is visible, in one sentence." },
          shown: { ...text, description: "The text on the graphic exactly as shown, or an empty string." },
          fix: { ...text, description: "One concrete change to the edit." },
          scene: { ...text, description: "Id of the graphic it is about, or an empty string." },
        },
      },
    },
    score: { type: "integer" },
  },
};

/** Has the model look at the finished video and list what a viewer would mind. */
export async function reviewVideo(input: ReviewInput, model: Model): Promise<ReviewResult> {
  const timeline = timelineOf(input.project, input.probes);
  const at = (expr: number | string) => (timeline.time(expr, "").seconds ?? 0).toFixed(1);
  const spelling = (input.project.captions || undefined)?.replace;
  const spoken = timeline.words.map((w) => w.text).join(" ");
  const scenes = input.project.scenes ?? [];
  const reply = await model({
    step: "review", system: SYSTEM, schema: SCHEMA,
    images: input.frames.map((path) => ({ path, mediaType: /\.png$/i.test(path) ? "image/png" : "image/jpeg" })),
    text: [
      `The video is ${timeline.duration.toFixed(1)} seconds long.`,
      ...(input.context ? [`Notes about the video:\n<notes>\n${input.context.trim()}\n</notes>`] : []),
      `Transcript with the second each word starts:\n<transcript>\n${timeline.words.map((w) => `${spelling?.[w.ref] || w.text}@${w.start.toFixed(1)}`).join(" ")}\n</transcript>`,
      scenes.length === 0 ? "No graphics were added." : `Graphics that were added:\n${scenes.map((s) => `- ${s.id} (${s.template}), ${at(s.start)} to ${at(s.end)} s: ${JSON.stringify(s.props)}`).join("\n")}`,
      `Captions are ${input.project.captions === false ? "off" : "on"}.`,
      "Review the frames.",
    ].join("\n\n"),
  }, input.signal);
  input.signal?.throwIfAborted();

  const answer = reply.json as { score?: unknown; defects?: unknown } | null;
  if (typeof answer !== "object" || answer === null || !Number.isFinite(Number(answer.score ?? Number.NaN)) || !Array.isArray(answer.defects)) {
    throw new FleeceError({ code: "model-failed", severity: "error", where: "model.review", message: "The model's review has no score or no list of defects.", fix: "Run the review again, or use a model that supports JSON Schema output." });
  }
  const { values, scaled } = spokenNumbers(spoken);
  const heard = new Set([...values, ...scaled]);
  const defects = (answer.defects as Record<string, unknown>[]).flatMap((d): Defect[] => {
    const kind = KINDS.find((k) => k === d.kind) ?? "other";
    const numbers = findNumbers(String(d.shown ?? ""));
    // Models doubt unusual numbers. If all of them are in the transcript, the graphic is right.
    if (kind === "wrong-fact" && numbers.length > 0 && numbers.every((n) => n.values.some((v) => heard.has(v)))) return [];
    const scene = scenes.find((s) => s.id === d.scene)?.id;
    return [{
      time: Math.min(timeline.duration, Math.max(0, Number(d.time) || 0)), kind, severity: d.severity === "major" ? "major" : "minor",
      what: String(d.what ?? ""), fix: String(d.fix ?? ""), ...(scene === undefined ? {} : { scene }),
    }];
  });
  return {
    score: Math.min(10, Math.max(0, Number(answer.score))),
    defects: defects.sort((a, b) => a.time - b.time),
    usage: reply.usage ?? { inputTokens: 0, outputTokens: 0 },
  };
}
