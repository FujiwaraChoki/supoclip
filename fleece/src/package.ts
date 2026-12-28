import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";

/** The folder with package.json, templates, themes, fonts and models: the package itself, or dist/ after a build. */
const root = (() => {
  let dir = import.meta.dirname;
  while (!existsSync(join(dir, "package.json"))) {
    if (dirname(dir) === dir) throw new Error("Fleece is incomplete: there is no package.json above its code. Copy the whole dist folder.");
    dir = dirname(dir);
  }
  return dir;
})();

export const packageFile = (...parts: string[]): string => join(root, ...parts);
export const engineVersion = (): string => (JSON.parse(readFileSync(packageFile("package.json"), "utf8")) as { version: string }).version;
