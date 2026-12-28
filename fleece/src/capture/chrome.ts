import { execFileSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { basename, delimiter, join } from "node:path";
import { FleeceError } from "../errors.ts";

const NAME = process.platform === "win32" ? "chrome-headless-shell.exe" : "chrome-headless-shell";
export const INSTALL_CHROME = "npx @puppeteer/browsers install chrome-headless-shell@stable --path ~/.cache/puppeteer";

/**
 * The first chrome-headless-shell that starts: FLEECE_CHROME, then what Puppeteer and Playwright
 * downloaded (newest first), then PATH. When one is chosen, nothing else is tried.
 */
export function findChrome(chosen = process.env.FLEECE_CHROME): { path: string; version: string } | undefined {
  for (const path of chosen ? [chosen] : installed()) {
    const version = versionOf(path);
    if (version) return { path, version };
  }
  return undefined;
}

export function chromeMissing(chosen = process.env.FLEECE_CHROME): FleeceError {
  return new FleeceError({
    code: "chrome-not-found",
    severity: "error",
    where: "chrome",
    message: chosen
      ? `"${chosen}" is not a chrome-headless-shell that starts on this machine.`
      : "No chrome-headless-shell that starts on this machine was found in ~/.cache/puppeteer, ~/.cache/ms-playwright or PATH.",
    fix: chosen
      ? "Set FLEECE_CHROME to the chrome-headless-shell program itself (not to normal Chrome, and not to its folder), or unset it."
      : `Run: ${INSTALL_CHROME}`,
  });
}

function versionOf(path: string): string | undefined {
  // Normal Chrome opens windows and has no exact frame control, so only the headless shell will do.
  if (!basename(path).includes("headless") || !existsSync(path)) return undefined;
  try {
    const text = execFileSync(path, ["--version"], { encoding: "utf8", timeout: 20_000, stdio: ["ignore", "pipe", "ignore"] });
    return /\d+(\.\d+){1,3}/.exec(text)?.[0];
  } catch {
    return undefined;
  }
}

function installed(): string[] {
  const caches = [join(homedir(), ".cache/puppeteer/chrome-headless-shell"), join(homedir(), ".cache/ms-playwright")];
  if (process.platform === "darwin") caches.push(join(homedir(), "Library/Caches/ms-playwright"));
  // <cache>/<version>/<name for the platform>/<program>
  const cached = caches.flatMap((cache) =>
    newestFirst(list(cache).filter((dir) => cache.includes("puppeteer") || dir.startsWith("chromium_headless_shell")))
      .flatMap((version) => list(join(cache, version)).flatMap((platform) =>
        [NAME, "headless_shell"].map((name) => join(cache, version, platform, name)))));
  const onPath = (process.env.PATH ?? "").split(delimiter).filter(Boolean).map((dir) => join(dir, NAME));
  return [...cached, ...onPath].filter((path) => existsSync(path));
}

const newestFirst = (versions: string[]): string[] =>
  versions.sort((a, b) => b.localeCompare(a, "en", { numeric: true }));

function list(dir: string): string[] {
  try {
    return readdirSync(dir);
  } catch {
    return [];
  }
}
