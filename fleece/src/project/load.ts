import { readFile, stat } from "node:fs/promises";
import { dirname, extname, resolve } from "node:path";
import { importWords } from "../analyze/words.ts";
import { FleeceError, type Problem } from "../errors.ts";
import type { FaceSample, Project, Shot, Subject } from "../types.ts";
import { parseTemplate } from "../template/index.ts";
import { parseVideoHtml, type ParsedVideo } from "./html.ts";
import { fileProblem, IMAGE } from "./paths.ts";
import { error } from "./problems.ts";
import { isSoundFile, validate, validateProject } from "./validate.ts";

const reason = (e: unknown): string => (e instanceof Error ? e.message.split("\n")[0]! : String(e));

/** Room for the transcript and the faces of a whole day, and no more than JSON.parse handles in a moment. */
const MAX_BYTES = 64 * 1024 * 1024;

async function readText(path: string): Promise<string> {
  if ((await stat(path)).size > MAX_BYTES) throw new Error(`it is larger than ${MAX_BYTES / 1024 / 1024} MB`);
  return readFile(path, "utf8");
}

/**
 * Opens video.html or project.json: reads the transcript, face, shot and template files it names and makes every path
 * absolute. With `roots`, only files inside those folders are read.
 */
export async function loadProject(path: string, roots?: string[]): Promise<ParsedVideo> {
  let text: string;
  try {
    text = await readText(path);
  } catch (e) {
    return { problems: [error("missing-file", path, `The project cannot be read: ${reason(e)}`, "Check the path of the project file.")] };
  }

  let parsed: ParsedVideo;
  if (extname(path).toLowerCase() !== ".json") parsed = parseVideoHtml(text, path);
  else {
    try {
      parsed = validate(JSON.parse(text.replace(/^\uFEFF/, "")), { files: true });
    } catch (e) {
      return { problems: [error("bad-json", path, `This is not valid JSON: ${reason(e)}`, "Correct the JSON at that place.")] };
    }
  }
  if (!parsed.project) return parsed;

  const folder = dirname(resolve(path));
  const problems = [...parsed.problems], files = [path];
  const project = structuredClone(parsed.project);
  makeAbsolute(project, folder, roots);
  const read = async (file: string): Promise<string> => {
    const problem = fileProblem(resolve(folder, file), roots);
    if (problem) throw new FleeceError(error(problem.code, file, problem.message, problem.fix));
    files.push(resolve(folder, file));
    return readText(resolve(folder, file));
  };
  const failed = (where: string, file: string, holds: string, e: unknown): void => {
    const place = parsed.locate?.(where) ?? where;
    if (e instanceof FleeceError) problems.push(...e.problems.map((p) => ({ ...p, where: place })));
    else problems.push(error("unreadable-file", place, `${file} cannot be read: ${reason(e)}`, `Check that the file exists and holds ${holds}.`));
  };
  await Promise.all(Object.entries(project.sources).flatMap(([name, source]) =>
    (["words", "shots", "faces", "subjects"] as const).map(async (key) => {
      const file: unknown = source[key];
      if (typeof file !== "string") return;
      try {
        const json: unknown = JSON.parse(await read(file));
        if (key === "words") source.words = importWords(json);
        else if (key === "shots") source.shots = json as Shot[];
        else if (key === "faces") source.faces = json as FaceSample[];
        else source.subjects = json as Subject[];
      } catch (e) {
        failed(`sources.${name}.${key}`, file, `the ${key} as JSON`, e);
      }
    })));
  project.templates &&= Object.fromEntries(await Promise.all(Object.entries(project.templates).map(async ([id, source]) => {
    if (source.includes("<")) return [id, source];
    try {
      const text = await read(source);
      // In video.html a template goes by its file name until its own name is known. A faulty one is reported by loadLibrary.
      return [id.includes("@") ? id : parseTemplate(text).template?.id ?? id, text];
    } catch (e) {
      failed(`templates["${id}"]`, source, "a template", e);
      return [id, source];
    }
  })));
  if (problems.length > parsed.problems.length) return { problems };

  // The lists that came from files have not been checked yet. Problems of single scenes are already in the list.
  const checked = validateProject(project);
  return checked.project ? { project, problems, files, ...(parsed.locate ? { locate: parsed.locate } : {}) } : { problems: [...problems, ...checked.problems.filter((p) => p.scene === undefined)] };
}

function makeAbsolute(project: Project, folder: string, roots: string[] | undefined): void {
  const absolute = (file: string): string => (fileProblem(file)?.code === "remote-file" ? file : resolve(folder, file));
  for (const source of Object.values(project.sources)) source.path = absolute(source.path);
  for (const item of project.media ?? []) if (typeof item?.path === "string") item.path = absolute(item.path);
  if (project.audio?.music) project.audio.music.path = absolute(project.audio.music.path);
  for (const cue of project.audio?.sounds ?? []) if (isSoundFile(cue.sound)) cue.sound = absolute(cue.sound);

  // Only the template knows which props are pictures, so a prop counts as one when it names a picture that may be used here.
  const pictures = (value: unknown): unknown => {
    if (typeof value === "string") return IMAGE.test(value) && !fileProblem(resolve(folder, value), roots) ? resolve(folder, value) : value;
    if (Array.isArray(value)) return value.map(pictures);
    if (typeof value === "object" && value !== null) return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, pictures(v)]));
    return value;
  };
  for (const scene of project.scenes ?? []) if (scene?.props) scene.props = pictures(scene.props) as Record<string, unknown>;
}
