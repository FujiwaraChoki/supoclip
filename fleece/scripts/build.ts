/**
 * Compiles src/ and puts everything the engine reads at run time beside it, so that dist/ works on its own:
 * copy it anywhere with node_modules next to it or above it.
 *
 *   node scripts/build.ts [--out <folder>]
 */
import { execFileSync } from "node:child_process";
import { chmodSync, cpSync, existsSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { parseArgs } from "node:util";

const root = dirname(import.meta.dirname);
const { values } = parseArgs({ options: { out: { type: "string" } } });
const out = resolve(values.out ?? join(root, "dist"));

// The folder is emptied first, so it must be a former build and not, say, somebody's home.
if (existsSync(out) && readdirSync(out).length > 0 && !existsSync(join(out, "src/cli/main.js"))) {
  console.error(`${out} holds something other than a build of Fleece. Choose an empty or new folder.`);
  process.exit(1);
}
rmSync(out, { recursive: true, force: true });
execFileSync(join(root, "node_modules/.bin/tsc"), ["-p", join(root, "tsconfig.build.json"), "--outDir", out], { stdio: "inherit" });

// The page script and its styles go along as they are: buildDocument reads their text.
const files = ["src/runtime/runtime.js", "src/runtime/base.css", "templates", "themes", "fonts", "models", "LICENSE", "THIRD_PARTY_NOTICES.md"];
for (const file of files) cpSync(join(root, file), join(out, file), { recursive: true });
chmodSync(join(out, "src/cli/main.js"), 0o755);

// Marks the root for the code inside, and makes Node read the files as modules.
const { name, version, type, license, engines, dependencies, optionalDependencies } = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as Record<string, unknown>;
writeFileSync(join(out, "package.json"), `${JSON.stringify({ name, version, private: true, type, license, engines, dependencies, optionalDependencies }, null, 2)}\n`);
console.log(`Built ${out}`);
