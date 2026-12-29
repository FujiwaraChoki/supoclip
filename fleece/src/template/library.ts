/** The set of templates a project can use: the built-in ones plus those that travel with the project. */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import type { Problem } from "../errors.ts";
import { packageFile } from "../package.ts";
import type { Template } from "../types.ts";
import { parseTemplate } from "./parse.ts";
import { Report } from "./report.ts";

export interface Library {
  get(id: string): Template | undefined;
  /** The newest version of each. */
  list(kind?: "scene" | "caption"): Template[];
  all(): Template[];
}

const MAX_EXTRA = 50;

/** `extra` holds template sources by id. Templates with errors are left out and reported. */
export function loadLibrary(dir: string = packageFile("templates"), extra: Record<string, string> = {}): { library: Library; problems: Problem[] } {
  return loadFromDir(dir, extra);
}

/**
 * Loads only the templates named in `needed` (plus any project-supplied `extra` templates) immediately;
 * remaining files in `dir` are parsed on demand if `.get()`, `.list()`, or `.all()` asks for them.
 */
export function loadProjectLibrary(
  dir: string = packageFile("templates"),
  extra: Record<string, string> = {},
  needed: Iterable<string> = [],
): { library: Library; problems: Problem[] } {
  return loadFromDir(dir, extra, new Set(needed));
}

function loadFromDir(
  dir: string,
  extra: Record<string, string>,
  needed?: Set<string>,
): { library: Library; problems: Problem[] } {
  const out = new Report();
  const problems: Problem[] = [];
  const templates = new Map<string, Template>();
  const pending = new Map<string, { path: string; name: string; version: string }>();

  const parseEntry = ({ path, name, version }: { path: string; name: string; version: string }, reportOut: Report, reportProblems: Problem[]): void => {
    const where = `templates/${name}/${version}.html`;
    const parsed = parseTemplate(readFileSync(path, "utf8"), where);
    reportProblems.push(...parsed.problems);
    if (!parsed.template) return;
    const { id } = parsed.template;
    if (id !== `${name}@${version}`) reportOut.error("template-path", where, `The file says it is ${id}.`, `Move it to templates/${id.replace("@", "/")}.html, or correct name and version.`);
    else templates.set(id, parsed.template);
  };

  const extras = Object.entries(extra);
  const extraIds = new Set(extras.slice(0, MAX_EXTRA).map(([id]) => id));
  for (const file of templateFiles(dir, out)) {
    const expectedId = `${file.name}@${file.version}`;
    if (!needed || needed.has(expectedId) || extraIds.has(expectedId)) parseEntry(file, out, problems);
    else pending.set(expectedId, file);
  }

  if (extras.length > MAX_EXTRA) out.error("too-many-templates", "templates", `The project brings ${extras.length} templates.`, `Keep at most ${MAX_EXTRA}.`);
  for (const [id, source] of extras.slice(0, MAX_EXTRA)) {
    const where = `templates["${id.slice(0, 60)}"]`;
    if (typeof source !== "string") {
      out.error("bad-template", where, "This is not a template source.", "Store the full text of the template file.");
      continue;
    }
    const parsed = parseTemplate(source, where);
    problems.push(...parsed.problems);
    if (!parsed.template) continue;
    const builtIn = templates.get(id);
    if (parsed.template.id !== id) out.error("template-path", where, `The template says it is ${parsed.template.id}.`, `Store it under "${parsed.template.id}".`);
    else if (builtIn && builtIn.sha256 !== parsed.template.sha256) out.error("template-exists", where, `${id} is a built-in template and cannot be replaced.`, "Give your version another name.");
    else templates.set(id, parsed.template);
  }

  if (pending.size === 0) {
    return { library: createLibrary([...templates.values()]), problems: [...problems, ...out.problems] };
  }

  let materialized: Library | undefined;
  const materialize = (): Library => {
    if (materialized) return materialized;
    for (const file of pending.values()) parseEntry(file, new Report(), []);
    pending.clear();
    return (materialized = createLibrary([...templates.values()]));
  };
  const library: Library = {
    get(id) {
      if (materialized) return materialized.get(id);
      const hit = templates.get(id);
      if (hit) return hit;
      const file = pending.get(id);
      if (!file) return undefined;
      pending.delete(id);
      parseEntry(file, new Report(), []);
      return templates.get(id);
    },
    list: (kind) => materialize().list(kind),
    all: () => materialize().all(),
  };
  return { library, problems: [...problems, ...out.problems] };
}

export function createLibrary(templates: Template[]): Library {
  const sorted = [...templates].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : a.version - b.version));
  const byId = new Map(sorted.map((t) => [t.id, t]));
  const newest = [...new Map(sorted.map((t) => [t.name, t])).values()];
  return {
    get: (id) => byId.get(id),
    list: (kind) => newest.filter((t) => kind === undefined || t.kind === kind),
    all: () => [...sorted],
  };
}

function templateFiles(dir: string, out: Report): { path: string; name: string; version: string }[] {
  if (!existsSync(dir)) {
    out.error("missing-folder", dir, "The template folder does not exist.", "Pass the folder that contains <name>/<version>.html.");
    return [];
  }
  const files: { path: string; name: string; version: string }[] = [];
  for (const folder of readdirSync(dir, { withFileTypes: true }).filter((e) => e.isDirectory()).sort((a, b) => (a.name < b.name ? -1 : 1))) {
    for (const entry of readdirSync(join(dir, folder.name)).sort()) {
      if (!entry.endsWith(".html")) continue;
      files.push({ path: join(dir, folder.name, entry), name: folder.name, version: entry.slice(0, -5) });
    }
  }
  return files;
}
