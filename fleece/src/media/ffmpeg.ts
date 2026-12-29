import { spawn } from "node:child_process";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { onProcessEnd, withScratch } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";

export interface FfmpegOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  cwd?: string;
  /** "info" when the caller reads measurements from stderr. */
  loglevel?: "error" | "info";
  /** Called about twice a second with the number of frames written so far. */
  onFrames?: (frames: number) => void;
}

/** Linux refuses a single argument over 128 KiB. Forty clips that follow a moving face go past it. */
const MAX_ARGUMENT = 100_000;
const KEEP_STDERR = 256 * 1024;
/** What ffprobe is asked for fits into a few KB. A file with megabytes of made-up stream data must not fill our memory. */
const MAX_STDOUT = 4 * 1024 * 1024;

/**
 * What a crafted file may make FFmpeg do. No network addresses, and only formats that hold their own picture and sound:
 * playlists name other files, AviSynth scripts run programs, and a small SVG can draw for hours.
 */
const FORMATS = "mov,matroska,avi,mpegts,mpeg,flv,asf,mxf,ogg,gif,wav,w64,mp3,aac,flac,aiff,caf,amr,image2,png_pipe,apng,jpeg_pipe,webp_pipe,webp_anim,bmp_pipe,tiff_pipe,lavfi";
export const CONFINED = ["-protocol_whitelist", "file,pipe", "-format_whitelist", FORMATS];

/** 8192 x 8192. FFmpeg would need gigabytes for the largest pictures a small file can hold. */
export const PIXEL_LIMIT = 8192 ** 2;
/** For inputs with a picture. */
export const MAX_PIXELS = ["-max_pixels", String(PIXEL_LIMIT)];

/** An FFmpeg input. The prefix keeps names like "-x.mp4" or "concat:a|b" from meaning anything else. */
export const fileUrl = (path: string): string => `file:${path}`;

/** Runs FFmpeg with an argument array (never a shell). Rejects with a FleeceError that quotes what went wrong. */
export async function runFfmpeg(args: string[], options: FfmpegOptions = {}): Promise<{ stderr: string }> {
  const { onFrames } = options;
  const full = ["-nostdin", "-hide_banner", "-v", options.loglevel ?? "error", "-nostats", "-y", ...(onFrames ? ["-progress", "pipe:1"] : []),
    ...args.flatMap((arg) => (arg === "-i" ? [...CONFINED, arg] : [arg]))];
  const read = onFrames && ((text: string): void => {
    const frames = /^frame=\s*(\d+)/m.exec(text.slice(text.lastIndexOf("frame=")))?.[1];
    if (frames) onFrames(Number(frames));
  });
  const graph = full.indexOf("-filter_complex") + 1;
  if (graph === 0 || full[graph]!.length <= MAX_ARGUMENT) return run("ffmpeg", full, options, read);
  return withScratch("graph", async (dir) => {
    const file = join(dir, "graph.txt");
    await writeFile(file, full[graph]!);
    return run("ffmpeg", full.with(graph - 1, await graphFileOption()).with(graph, file), options, read);
  });
}

/** For example "7.1.2". */
let version: Promise<string> | undefined;
export const ffmpegVersion = (): Promise<string> =>
  (version ??= run("ffmpeg", ["-version"], {}).then(({ stdout }) => /^ffmpeg version n?(\S+)/.exec(stdout)?.[1] ?? "unknown", (error: unknown) => {
    version = undefined;
    throw error;
  }));

/** FFmpeg 7 replaced -filter_complex_script with -/filter_complex, and later versions dropped the old name. */
const graphFileOption = async (): Promise<string> => (Number.parseInt(await ffmpegVersion()) < 7 ? "-filter_complex_script" : "-/filter_complex");

/** Runs ffprobe on a file and returns what it prints, or hands it to `read` as it comes. */
export async function runFfprobe(path: string, show: string[], read?: (text: string) => void, signal?: AbortSignal): Promise<string> {
  const args = ["-hide_banner", "-v", "error", ...CONFINED, ...MAX_PIXELS, ...show, "-i", fileUrl(path)];
  return (await run("ffprobe", args, { timeoutMs: 60_000, signal }, read)).stdout;
}

function run(program: string, args: string[], options: FfmpegOptions, read?: (text: string) => void): Promise<{ stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    options.signal?.throwIfAborted();
    const child = spawn(program, args, { cwd: options.cwd, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "", stderr = "", timedOut = false;
    child.stdout.setEncoding("utf8").on("data", (text: string) => {
      if (read) return read(text);
      stdout += text;
      if (stdout.length > MAX_STDOUT) kill();
    });
    child.stderr.setEncoding("utf8").on("data", (text: string) => { stderr = (stderr + text).slice(-KEEP_STDERR); });
    const kill = () => void child.kill("SIGKILL");
    const forget = onProcessEnd(kill);
    const timer = options.timeoutMs === undefined ? undefined : setTimeout(() => { timedOut = true; kill(); }, options.timeoutMs);
    options.signal?.addEventListener("abort", kill, { once: true });
    const finish = (settle: () => void) => {
      forget();
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", kill);
      settle();
    };
    child.on("error", (error: NodeJS.ErrnoException) => finish(() => reject(error.code === "ENOENT" ? notInstalled(program) : error)));
    child.on("close", (code) => finish(() => {
      if (options.signal?.aborted) reject(options.signal.reason);
      else if (timedOut) reject(failure("ffmpeg-timeout", `${program} was stopped after ${options.timeoutMs! / 1000} s.`, "Shorten the video, allow more threads or raise timeoutMs."));
      else if (stdout.length > MAX_STDOUT) reject(failure("ffmpeg-failed", `${program} had far too much to say about the file.`, "Export the file again without its extra data."));
      else if (code !== 0) reject(failure("ffmpeg-failed", `${program} failed: ${usefulLine(stderr)}`, "Check that the file named in the message exists and plays, then render again."));
      else resolve({ stdout, stderr });
    }));
  });
}

const failure = (code: string, message: string, fix: string) => new FleeceError({ code, severity: "error", where: "ffmpeg", message, fix });

const notInstalled = (program: string) =>
  failure("ffmpeg-missing", `${program} is not installed or not on PATH.`, "Install FFmpeg 6.1 or newer, including ffprobe, and make sure it is on PATH.");

/** FFmpeg reports the cause first and then every consequence of it, so the first specific complaint is the one to show. */
export function usefulLine(stderr: string): string {
  const lines = stderr.split(/[\r\n]+/).map((line) => line.replace(/^(\[[^\]]*\] ?)+/, "").trim()).filter(Boolean);
  const generic = /^(Conversion failed|Error (while|opening (input|output) files?|initializing|sending|submitting|reinitializing|marking)|Failed to (inject|configure)|Nothing was written|Task finished|Terminating|Exiting|Could not open encoder|Error : )/i;
  const complaint = /error|invalid|no such|not (found|allowed|supported|permitted|on whitelist)|unable|fail|cannot|could not|denied|unknown|no space|moov/i;
  return (lines.find((l) => complaint.test(l) && !generic.test(l)) ?? lines.find((l) => !generic.test(l)) ?? lines.at(-1) ?? "no message").slice(0, 400);
}
