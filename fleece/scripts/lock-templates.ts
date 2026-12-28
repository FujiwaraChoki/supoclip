/**
 * Pins every released template to a hash, so old videos keep their look.
 *
 *   node scripts/lock-templates.ts                       add new templates to templates.lock.json
 *   node scripts/lock-templates.ts --unreleased chart@1   accept a change to a template no video uses yet
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { formatProblem, hasErrors } from "../src/errors.ts";
import { loadLibrary } from "../src/template/index.ts";

export type Lock = Record<string, string>;

/** The new lock, or the reasons why it must not be written. */
export function updateLock(lock: Lock, templates: { id: string; sha256: string }[], unreleased: string[]): { lock: Lock; refused: string[] } {
  const current = new Map(templates.map((t) => [t.id, t.sha256]));
  const refused: string[] = [];
  for (const [id, sha256] of Object.entries(lock)) {
    if (current.get(id) === sha256 || unreleased.includes(id)) continue;
    const [name, version] = id.split("@");
    refused.push(current.has(id)
      ? `${id} has changed since it was released. Undo the change and put the new look in templates/${name}/${Number(version) + 1}.html.`
      : `${id} was released and is gone. Restore templates/${name}/${version}.html.`);
  }
  for (const id of unreleased) if (!current.has(id) && !Object.hasOwn(lock, id)) refused.push(`There is no template ${id}.`);
  const next = Object.fromEntries([...current].sort(([a], [b]) => (a < b ? -1 : 1)));
  return refused.length ? { lock, refused } : { lock: next, refused };
}

function main(args: string[]): void {
  const unreleased = args.flatMap((arg, i) => (args[i - 1] === "--unreleased" ? [arg] : []));
  if (args.length !== unreleased.length * 2) fail(["Usage: node scripts/lock-templates.ts [--unreleased <name@version>]..."]);
  const root = join(import.meta.dirname, "..");
  const file = join(root, "templates.lock.json");
  const { library, problems } = loadLibrary(join(root, "templates"));
  if (hasErrors(problems)) fail(problems.map(formatProblem));

  const before = existsSync(file) ? (JSON.parse(readFileSync(file, "utf8")) as Lock) : {};
  const { lock, refused } = updateLock(before, library.all(), unreleased);
  if (refused.length) fail(refused);
  writeFileSync(file, `${JSON.stringify(lock, null, 2)}\n`);
  console.log(`${Object.keys(lock).length} templates locked.`);
}

function fail(lines: string[]): never {
  console.error(lines.join("\n"));
  process.exit(1);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) main(process.argv.slice(2));
