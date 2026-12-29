import { spawn } from "node:child_process";
import type { FileHandle } from "node:fs/promises";
import type { Readable } from "node:stream";
import { FleeceError } from "../errors.ts";
import { CONFINED, fileUrl, MAX_PIXELS } from "../media/ffmpeg.ts";

export interface Frame { /** Seconds in the source file. */ t: number; /** width × height × 3 bytes, RGB. */ pixels: Buffer; /** Part of it that is picture; smaller only when letterboxed. */ picture: { width: number; height: number } }

/** One way to look at the frames of a file. */
export interface View {
  width: number;
  height: number;
  /** Extra filters before scaling, for example to pick a few frames per second. */
  select?: string;
  /** Letterbox into width × height (picture at the top left) instead of stretching. */
  letterbox?: boolean;
}

export interface Span {
  /** Source seconds. */
  from?: number;
  to?: number;
  signal?: AbortSignal;
  /** Optional worker output for text detection. These frames go straight to the open file. */
  writing?: { step: number; height: number; file: FileHandle };
}

/** Small decoded frames with their exact times. Works with variable frame rates because the time comes from each frame. */
export function readFrames(path: string, options: View & Span): AsyncGenerator<Frame> {
  return readViews(path, [options], options)[0]!;
}

/**
 * The same for several views of one file, which is decoded once for all of them: decoding costs more than anything that is done with
 * the small frames. All views have to be read at the same time, because FFmpeg waits for the slowest.
 */
export function readViews(path: string, views: View[], { from = 0, to, signal, writing }: Span): AsyncGenerator<Frame>[] {
  signal?.throwIfAborted();
  // Keep showinfo for every view on one graph so their log lines cannot interleave.
  const graph = [`[0:v:0]split=${views.length}${views.map((_, i) => `[in${i}]`).join("")}`, ...views.map(({ width, height, select, letterbox }, i) => `[in${i}]${[
    select, `scale=${width}:${height}:flags=area${letterbox ? ":force_original_aspect_ratio=decrease" : ""}`,
    // showinfo prints one line per frame, with its time and its size before padding.
    "format=rgb24", `showinfo@view${i}=checksum=0`, letterbox && `pad=${width}:${height}:0:0`,
  ].filter(Boolean).join(",")}[view${i}]`)];
  // Decoding can run ahead of analysis. The small scalers and raw frame writers cost more to split across cores than to run once.
  const outputs = views.flatMap((_, i) => ["-map", `[view${i}]`, "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", `pipe:${i + 3}`]);
  const stdio = views.map(() => "pipe" as const);
  if (writing) {
    const { height, step } = writing;
    if (!Number.isInteger(height) || height < 2 || height > 960 || !Number.isFinite(step) || step < 1 || step > 900) {
      throw new RangeError("Invalid text sample size or interval");
    }
    // Match the worker's input seek to half a step, including how it rounds to the source time base.
    // The fps filter chooses the last frame in each bucket. A select at the centre would change the text.
    const skip = (step / 2).toFixed(3);
    graph.push(`[0:v:0]trim=start=${skip},setpts=PTS-round(${skip}/TB),` +
      `fps=${(1 / step).toFixed(6)}:round=down:start_time=0,trim=end_frame=40,scale=480:${height},format=bgr24[writing]`);
    outputs.push("-map", "[writing]", "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", `pipe:${3 + views.length}`);
  }
  const child = spawn("ffmpeg", [
    "-hide_banner", "-nostats", "-nostdin", "-filter_complex_threads", "1", "-threads", "2",
    ...(from > 0 ? ["-ss", from.toFixed(6)] : []), ...(to === undefined ? [] : ["-t", (to - from).toFixed(6)]),
    ...CONFINED, ...MAX_PIXELS, "-i", fileUrl(path), "-filter_complex", graph.join(";"), ...outputs,
  ], { stdio: ["ignore", "ignore", "pipe", ...stdio, ...(writing ? [writing.file.fd] : [])] });
  const stop = (): void => void child.kill("SIGKILL");
  signal?.addEventListener("abort", stop, { once: true });

  const infos: Omit<Frame, "pixels">[][] = views.map(() => []);
  let log = "", line = "";
  let logEnded = false;
  const stderr = child.stderr as Readable;
  stderr.once("close", () => { logEnded = true; });
  stderr.setEncoding("utf8").on("data", (chunk: string) => {
    const lines = (line + chunk).split("\n");
    line = lines.pop() ?? "";
    for (const text of lines) {
      const [, view, time, w, h] = /^\[showinfo@view(\d+) .*pts_time:\s*(-?[\d.]+).* s:(\d+)x(\d+)/.exec(text) ?? [];
      if (time !== undefined) infos[Number(view)]!.push({ t: from + Number(time), picture: { width: Number(w), height: Number(h) } });
      else if (!text.includes("showinfo@view")) log = (log + text + "\n").slice(-2000);
    }
  });
  const closed = new Promise<number | Error>((resolve) => child.once("error", resolve).once("close", (code) => resolve(code ?? 1)));

  async function* read({ width, height }: View, view: number): AsyncGenerator<Frame> {
    const size = width * height * 3;
    let parts: Buffer[] = [], have = 0, index = 0;
    try {
      for await (const chunk of child.stdio[view + 3] as AsyncIterable<Buffer>) {
        parts.push(chunk);
        have += chunk.length;
        if (have < size) continue;
        let rest = Buffer.concat(parts);
        for (; rest.length >= size; rest = rest.subarray(size)) {
          // A frame's bytes can arrive before its log line.
          while (infos[view]!.length <= index && !logEnded) await new Promise((resolve) => setTimeout(resolve, 1));
          const info = infos[view]![index++];
          if (info) yield { ...info, pixels: rest.subarray(0, size) };
        }
        parts = [rest];
        have = rest.length;
      }
      const result = await closed;
      signal?.throwIfAborted();
      if (result !== 0) throw unreadable(path, result, log);
    } finally {
      // Also when the caller stops early. Nobody waits for the other views then.
      if (child.exitCode === null) child.kill();
      signal?.removeEventListener("abort", stop);
    }
  }
  return views.map(read);
}

function unreadable(path: string, result: number | Error, log: string): FleeceError {
  if (result instanceof Error) {
    return new FleeceError({ code: "ffmpeg-missing", severity: "error", where: path, message: `FFmpeg could not be started: ${result.message}`, fix: "Install ffmpeg 6.1 or newer and make sure it is on the PATH." });
  }
  return new FleeceError({
    code: "media-unreadable", severity: "error", where: path,
    message: `FFmpeg could not read the pictures of this file: ${log.trim().split("\n").at(-1) ?? "no details"}`,
    fix: "Check that the path is right and that the file plays and has a video track.",
  });
}
