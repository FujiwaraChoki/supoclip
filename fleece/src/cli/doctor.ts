import { execFile } from "node:child_process";
import { statfs } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { findChrome, chromeMissing } from "../capture/index.ts";
import { withScratch } from "../cleanup.ts";
import { createFleece } from "../engine/engine.ts";
import { FleeceError, type Problem } from "../errors.ts";
import { ffmpegVersion } from "../media/index.ts";
import { engineVersion, packageFile } from "../package.ts";
import { loadLibrary } from "../template/index.ts";
import type { Command } from "./command.ts";
import { exampleProject } from "./example.ts";

type Check = () => Promise<string>;
const run = promisify(execFile);

const problem = (code: string, severity: Problem["severity"], where: string, message: string, fix: string) => new FleeceError({ code, severity, where, message, fix });

/** The fallbacks of src/runtime/fonts.ts, with the Debian package each comes from. */
const SYSTEM_FONTS = [
  { family: "Noto Color Emoji", covers: "emoji", apt: "fonts-noto-color-emoji" },
  { family: "Noto Sans CJK", covers: "Chinese, Japanese and Korean", apt: "fonts-noto-cjk" },
  { family: "Noto Sans Arabic", covers: "Arabic", apt: "fonts-noto-core" },
  { family: "Noto Sans Devanagari", covers: "Devanagari", apt: "fonts-noto-core" },
];

const CHECKS: Record<string, Check> = {
  node: async () => {
    const [major = 0, minor = 0] = process.versions.node.split(".").map(Number);
    if (major < 22 || (major === 22 && minor < 18)) throw problem("node-old", "error", "node", `Node ${process.versions.node} is too old.`, "Install Node 22.18 or newer.");
    const { deno } = process.versions;
    return deno ? `Deno ${deno}, as Node ${process.versions.node}` : process.versions.node;
  },
  ffmpeg: async () => {
    const version = await ffmpegVersion();
    const [major = 99, minor = 0] = version.split(".").map((part) => Number.parseInt(part)).filter(Number.isFinite);
    if (major < 6 || (major === 6 && minor < 1)) throw problem("ffmpeg-old", "error", "ffmpeg", `FFmpeg ${version} is too old.`, "Install FFmpeg 6.1 or newer.");
    // The parts that depend on how FFmpeg was built: every build has the other filters. The test video below uses the lot.
    const [filters, encoders] = await Promise.all(["-filters", "-encoders"].map(async (list) => (await run("ffmpeg", ["-hide_banner", list], { maxBuffer: 1 << 24 })).stdout));
    const missing = [["libx264", encoders], ["drawtext", filters], ["zscale", filters]].filter(([name, text]) => !text!.includes(` ${name} `)).map(([name]) => name);
    if (missing.length > 0) throw problem("ffmpeg-incomplete", "error", "ffmpeg", `This FFmpeg was built without ${missing.join(", ")}.`, "Install the full FFmpeg of your system, or a static build with libx264, freetype and zimg.");
    return version;
  },
  chrome: async () => {
    const chrome = findChrome();
    if (!chrome) throw chromeMissing();
    return `${chrome.version} (${chrome.path})`;
  },
  faces: async () => {
    try {
      await import("onnxruntime-node");
      return "onnxruntime-node";
    } catch {
      throw problem("faces-unavailable", "warning", "onnxruntime-node", "Faces cannot be found, so crops stay in the middle.", "Run `pnpm add onnxruntime-node` if this machine should analyse footage.");
    }
  },
  fonts: async () => {
    // Emoji and scripts that the fonts of the package lack come from the system.
    const families = await run("fc-list", [":", "family"]).then(({ stdout }) => stdout, () => undefined);
    if (families === undefined) throw problem("fonts-unknown", "warning", "fonts", "The fonts of this system cannot be listed: fc-list does not run.", "Install fontconfig, or look for empty boxes in a preview with emoji and every script you need.");
    const missing = SYSTEM_FONTS.filter(({ family }) => !families.includes(family));
    if (missing.length === 0) return SYSTEM_FONTS.map(({ covers }) => covers).join(", ");
    const names = (key: "covers" | "family") => missing.map((font) => font[key]).join(", ");
    throw problem("missing-fonts", "warning", "fonts", `This system has no font for ${names("covers")}, which may show as empty boxes.`, `Install ${names("family")} (Debian and Ubuntu: apt install ${[...new Set(missing.map((font) => font.apt))].join(" ")}).`);
  },
  templates: async () => {
    const { library, problems } = loadLibrary();
    if (problems.length > 0) throw new FleeceError(problems);
    return `${library.all().length} in ${packageFile("templates")}`;
  },
  space: async () => {
    const { bavail, bsize } = await statfs(tmpdir());
    const free = (bavail * bsize) / 1e9;
    // Pictures of a minute of 1080 x 1920 scenes take about 200 MB.
    if (free < 2) throw problem("little-space", "warning", tmpdir(), `Only ${free.toFixed(1)} GB are free for temporary files.`, "Free some space, or set TMPDIR to a folder on a larger disk.");
    return `${free.toFixed(0)} GB in ${tmpdir()}`;
  },
};

/** The real thing, small: footage, a scene, sound and encoding. */
const testRender = (signal: AbortSignal): Promise<string> => withScratch("doctor", async (dir) => {
  const fleece = await createFleece({ concurrency: 1 });
  try {
    const template = loadLibrary().library.list("scene")[0];
    if (!template) throw problem("no-templates", "error", "templates", "The package has no scene templates.", "Install Fleece again.");
    const project = await exampleProject(template, { region: template.regions[0]!, dir });
    const { timings } = await fleece.render({ ...project, size: { width: 540, height: 960 } }, join(dir, "test.mp4"), { strict: true, signal });
    return `${template.id} in ${(timings.total / 1000).toFixed(1)} s`;
  } finally {
    await fleece.close();
  }
});

export const doctor: Command = {
  usage: "", summary: "Check that this machine has everything, and make a test video.", arity: [0, 0],
  examples: ["fleece doctor", "fleece doctor --json"],
  async run(_, __, signal) {
    const found: Record<string, string> = { fleece: engineVersion() };
    const problems: Problem[] = [];
    const look = async (name: string, check: Check): Promise<void> => {
      try {
        found[name] = await check();
      } catch (error) {
        if (!(error instanceof FleeceError)) throw error;
        problems.push(...error.problems);
        found[name] = error.problems.some((p) => p.severity === "error") ? "not working" : "limited";
      }
    };
    for (const [name, check] of Object.entries(CHECKS)) await look(name, check);
    if (!problems.some((p) => p.severity === "error")) await look("render", () => testRender(signal));
    return { data: { found }, text: Object.entries(found).map(([name, value]) => `  ${name.padEnd(10)} ${value}`).join("\n"), problems };
  },
};
