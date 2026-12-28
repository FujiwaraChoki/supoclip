import { existsSync, realpathSync, statSync } from "node:fs";
import { isAbsolute, relative, resolve } from "node:path";

export const IMAGE = /\.(png|jpe?g|webp|avif|gif|bmp|svg)$/i;

const isUrl = (path: string): boolean => /^[a-z][a-z0-9+.-]+:/i.test(path);

/** False for a name that is too long, too, which statSync throws about. */
function isFile(path: string): boolean {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

/** Why a file cannot be used, or undefined. With `roots`, only files inside those folders may be used, links included. */
export function fileProblem(path: string, roots?: string[]): { code: string; message: string; fix: string } | undefined {
  if (isUrl(path)) return { code: "remote-file", message: `${path} is not a file on this machine.`, fix: "Download it first and use the path of the file." };
  if (roots) {
    const real = (p: string): string => (existsSync(p) ? realpathSync(p) : resolve(p));
    const file = real(path);
    const allowed = roots.some((root) => { const way = relative(real(root), file); return way !== "" && way.split(/[\\/]/)[0] !== ".." && !isAbsolute(way); });
    if (!allowed) return { code: "file-not-allowed", message: `${path} is outside the folders this video may use.`, fix: `Copy the file into ${roots.join(" or ")}.` };
  }
  if (!isFile(path)) return { code: "missing-file", message: `There is no file at ${path}.`, fix: "Correct the path; relative paths start at the folder of the project file." };
  return undefined;
}
