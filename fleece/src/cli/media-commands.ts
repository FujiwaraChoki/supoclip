import { open, readFile, rm, writeFile, type FileHandle } from "node:fs/promises";
import { basename, extname, join } from "node:path";
import { detectShots, detectShotsAndFaces, importWords } from "../analyze/index.ts";
import { readFrames } from "../analyze/frames.ts";
import { SHOT_VIEW, shotsIn } from "../analyze/shots.ts";
import { FleeceError } from "../errors.ts";
import { probe } from "../media/index.ts";
import { usageProblem, type Command } from "./command.ts";

const stem = (path: string): string => path.slice(0, path.length - extname(path).length);

export const analyze: Command = {
  usage: "<talk.mp4>", summary: "Find shots and faces, so that crops follow people.", arity: [1, 1],
  options: {
    dir: { type: "string", help: "Where to put the files. Default: next to the footage." },
    "no-faces": { type: "boolean", help: "Only look for shots." },
    "writing-step": { type: "string", help: "Also save up to 40 BGR24 frames for text detection, 480 pixels wide. Give a sampling interval of at least one second." },
    thumbnails: { type: "boolean", help: "With --no-faces, save two 480px-wide JPEGs per second in one MJPEG file for clips up to two minutes." },
  },
  examples: ["fleece analyze talk.mp4", "fleece analyze talk.mp4 --no-faces"],
  async run([file], values, signal) {
    const info = await probe(file!);
    const base = typeof values.dir === "string" ? join(values.dir, basename(stem(file!))) : stem(file!);
    const step = Number(values["writing-step"]);
    const height = Math.floor(480 * info.height / info.width / 2) * 2;
    if (values["writing-step"] !== undefined && (values["no-faces"] || !Number.isFinite(step) || step < 1 || step > 900 ||
        !Number.isInteger(height) || height < 2 || height > 960)) {
      throw new FleeceError(usageProblem("Invalid text sampling options.", "Use --writing-step 1 to 900 with faces on and a video at least half as wide as it is tall."));
    }
    const samples = step ? `${base}.writing.bgr` : undefined;
    const thumbnails = values.thumbnails ? `${base}.thumbnails.mjpeg` : undefined;
    if (thumbnails && (!values["no-faces"] || !(info.duration > 0 && info.duration <= 120) || !info.width || info.height > info.width * 2)) {
      throw new FleeceError(usageProblem("Invalid thumbnail options.", "Use --no-faces on a video up to two minutes long and at least half as wide as it is tall."));
    }
    const { shots, faces } = await withSamples(samples ?? thumbnails, async (output) => {
      if (values["no-faces"]) {
        const shots = output
          ? await shotsIn(readFrames(file!, { ...SHOT_VIEW, signal, thumbnails: output }))
          : await detectShots(file!, { signal });
        return { shots, faces: undefined };
      }
      const writing = output ? { step, height, file: output } : undefined;
      return detectShotsAndFaces(file!, { signal, writing });
    });
    const files: Record<string, string> = { shots: `${base}.shots.json` };
    await writeFile(files.shots!, JSON.stringify(shots));
    let found = "";
    if (faces) {
      files.faces = `${base}.faces.json`;
      await writeFile(files.faces, JSON.stringify(faces, (_, v: unknown) => (typeof v === "number" ? Math.round(v * 10_000) / 10_000 : v)));
      found = `, faces in ${faces.filter((s) => s.faces.length > 0).length} of ${faces.length} samples`;
    }
    const attributes = Object.entries(files).map(([name, path]) => `${name}="${basename(path)}"`).join(" ");
    return { data: { ...info, shots: shots.length, files, ...(thumbnails ? { thumbnails } : {}), ...(step ? { writing: { path: samples, width: 480, height } } : {}) }, text: `${shots.length} shots${found}.\nUse them with: <source src="${basename(file!)}" ${attributes}></source>` };
  },
};

async function withSamples<T>(path: string | undefined, analyze: (output?: FileHandle) => Promise<T>): Promise<T> {
  if (!path) return analyze();
  const file = await open(path, "wx");
  try {
    try {
      return await analyze(file);
    } finally {
      await file.close();
    }
  } catch (error) {
    await rm(path, { force: true });
    throw error;
  }
}

export const words: Command = {
  usage: "<transcript.json>", summary: "Turn a transcript into Fleece's word list.", arity: [1, 1],
  options: { out: { type: "string", short: "o", help: "Where to put the words. Default: next to the transcript, as .words.json." }, print: { type: "boolean", help: "Print every word with its number and time." } },
  examples: ["fleece words assemblyai.json -o talk.words.json", "fleece words talk.words.json --print"],
  async run([file], values) {
    let json: unknown;
    try {
      json = JSON.parse(await readFile(file!, "utf8"));
    } catch (error) {
      throw new FleeceError({ code: "unreadable-file", severity: "error", where: file!, message: `It cannot be read as JSON: ${(error as Error).message}`, fix: "Pass the untouched JSON from AssemblyAI, Whisper, Deepgram or YouTube (json3)." });
    }
    const list = importWords(json);
    if (values.print) return { data: { words: list }, text: list.map((w, i) => `@w${i}\t${w.start.toFixed(2)}\t${w.text}`).join("\n") };
    const out = typeof values.out === "string" ? values.out : `${stem(file!)}.words.json`;
    await writeFile(out, JSON.stringify(list));
    return { data: { out, count: list.length }, text: `${out}: ${list.length} words, ${(list.at(-1)?.end ?? 0).toFixed(1)} s` };
  },
};
