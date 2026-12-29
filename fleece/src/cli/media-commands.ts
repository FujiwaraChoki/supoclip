import { open, readFile, rm, writeFile } from "node:fs/promises";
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
    thumbnails: { type: "boolean", help: "With --no-faces, save two 480px-wide JPEGs per second in one MJPEG file for clips up to two minutes." },
  },
  examples: ["fleece analyze talk.mp4", "fleece analyze talk.mp4 --no-faces"],
  async run([file], values, signal) {
    const info = await probe(file!);
    const base = typeof values.dir === "string" ? join(values.dir, basename(stem(file!))) : stem(file!);
    const thumbnails = values.thumbnails ? `${base}.thumbnails.mjpeg` : undefined;
    if (thumbnails && (!values["no-faces"] || !(info.duration > 0 && info.duration <= 120) || !info.width || info.height > info.width * 2)) {
      throw new FleeceError(usageProblem("Invalid thumbnail options.", "Use --no-faces on a video up to two minutes long and at least half as wide as it is tall."));
    }
    const { shots, faces } = values["no-faces"]
      ? { shots: await (thumbnails ? shotsAndThumbnails(file!, thumbnails, signal) : detectShots(file!, { signal })), faces: undefined }
      : await detectShotsAndFaces(file!, { signal });
    const files: Record<string, string> = { shots: `${base}.shots.json` };
    await writeFile(files.shots!, JSON.stringify(shots));
    let found = "";
    if (faces) {
      files.faces = `${base}.faces.json`;
      await writeFile(files.faces, JSON.stringify(faces, (_, v: unknown) => (typeof v === "number" ? Math.round(v * 10_000) / 10_000 : v)));
      found = `, faces in ${faces.filter((s) => s.faces.length > 0).length} of ${faces.length} samples`;
    }
    const attributes = Object.entries(files).map(([name, path]) => `${name}="${basename(path)}"`).join(" ");
    return { data: { ...info, shots: shots.length, files, ...(thumbnails ? { thumbnails } : {}) }, text: `${shots.length} shots${found}.\nUse them with: <source src="${basename(file!)}" ${attributes}></source>` };
  },
};

async function shotsAndThumbnails(path: string, output: string, signal: AbortSignal) {
  const thumbnails = await open(output, "wx");
  try {
    return await shotsIn(readFrames(path, { ...SHOT_VIEW, signal, thumbnails }));
  } catch (error) {
    await rm(output, { force: true });
    throw error;
  } finally {
    await thumbnails.close();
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
