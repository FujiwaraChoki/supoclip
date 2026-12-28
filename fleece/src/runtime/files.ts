import { readFileSync } from "node:fs";
import { join } from "node:path";
import { packageFile } from "../package.ts";

const cache = new Map<string, string>();
function read(path: string): string {
  let text = cache.get(path);
  if (text === undefined) cache.set(path, (text = readFileSync(path, "utf8")));
  return text;
}

/** A text file that lies next to this one. */
export const readOwn = (name: string): string => read(join(import.meta.dirname, name));
export const readTheme = (file: string): string => read(packageFile("themes", file));
