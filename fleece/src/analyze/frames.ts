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
  /** Worker thumbnails for long-view detection, recorded during the shot scan. */
  thumbnails?: FileHandle;
}

/** Small decoded frames with their exact times. Works with variable frame rates because the time comes from each frame. */
export function readFrames(path: string, options: View & Span): AsyncGenerator<Frame> {
  return readViews(path, [options], options)[0]!;
}

/**
 * The same for several views of one file, which is decoded once for all of them: decoding costs more than anything that is done with
 * the small frames. All views have to be read at the same time, because FFmpeg waits for the slowest.
 */
export function readViews(path: string, views: View[], { from = 0, to, signal, writing, thumbnails }: Span): AsyncGenerator<Frame>[] {
  signal?.throwIfAborted();
  if (!views.length) return [];
  // Keep showinfo for every view on one graph so their log lines cannot interleave.
  // Letterboxed views skip FFmpeg pad so black bars are not piped across IPC; padding happens directly while assembling each frame.
  const parts = views.map(({ width, height, select, letterbox }, i) => {
    const input = views.length === 1 ? "[0:v:0]" : `[in${i}]`;
    return `${input}${[
      select, `scale=${width}:${height}:flags=area${letterbox ? ":force_original_aspect_ratio=decrease" : ""}`,
      // showinfo prints one line per frame, with its time and its unpadded picture size.
      "format=rgb24", `showinfo@view${i}=checksum=0`,
    ].filter(Boolean).join(",")}[view${i}]`;
  });
  const graph = views.length === 1 ? parts : [`[0:v:0]split=${views.length}${views.map((_, i) => `[in${i}]`).join("")};${parts.join(";")}`];
  // One decode thread avoids frame-threading sync overhead and fits concurrency without oversubscription.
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
  } else if (thumbnails) {
    // Match the worker's stand-alone MJPEG stream. Leave the original PTS and colour conversion of
    // the shot detector alone, including on variable-rate footage.
    graph.push("[0:v:0]fps=2:start_time=0,trim=end_frame=240,scale=480:-2[thumbs]");
    outputs.push("-map", "[thumbs]", "-q:v", "4", "-threads", "1", "-f", "image2pipe", "-c:v", "mjpeg", `pipe:${views.length + 3}`);
  }
  const child = spawn("ffmpeg", [
    "-hide_banner", "-nostats", "-nostdin", "-filter_complex_threads", "1", "-threads", "1", "-an", "-sn", "-dn",
    ...(from > 0 ? ["-ss", from.toFixed(6)] : []), ...(to === undefined ? [] : ["-t", (to - from).toFixed(6)]),
    ...CONFINED, ...MAX_PIXELS, "-i", fileUrl(path), "-filter_complex", graph.join(";"), ...outputs,
  ], { stdio: ["ignore", "ignore", "pipe", ...stdio, ...(writing ? [writing.file.fd] : thumbnails ? [thumbnails.fd] : [])] });
  const stop = (): void => void child.kill("SIGKILL");
  signal?.addEventListener("abort", stop, { once: true });

  const infos: Omit<Frame, "pixels">[][] = views.map(() => []);
  const waiters: ((() => void) | undefined)[] = views.map(() => undefined);
  let log = "", line = "";
  let logEnded = false;
  const parseLine = (text: string): void => {
    if (text.startsWith("[showinfo@view")) {
      const [, view, time, w, h] = /^\[showinfo@view(\d+) .*pts_time:\s*(-?[\d.]+).* s:(\d+)x(\d+)/.exec(text) ?? [];
      if (time !== undefined) {
        const idx = Number(view);
        infos[idx]!.push({ t: from + Number(time), picture: { width: Number(w), height: Number(h) } });
        const wake = waiters[idx];
        waiters[idx] = undefined;
        wake?.();
      }
    } else if (!text.includes("showinfo@view")) {
      log = (log + text + "\n").slice(-2000);
    }
  };
  const stderr = child.stderr as Readable;
  stderr.once("close", () => {
    if (line) { parseLine(line); line = ""; }
    logEnded = true;
    for (let i = 0; i < waiters.length; i++) {
      const wake = waiters[i];
      waiters[i] = undefined;
      wake?.();
    }
  });
  stderr.setEncoding("utf8").on("data", (chunk: string) => {
    const lines = (line + chunk).split("\n");
    line = lines.pop() ?? "";
    for (const text of lines) parseLine(text);
  });
  const closed = new Promise<number | Error>((resolve) => child.once("error", resolve).once("close", (code) => resolve(code ?? 1)));

  const nextInfo = async (view: number, index: number): Promise<Omit<Frame, "pixels"> | undefined> => {
    while (infos[view]!.length <= index && !logEnded) {
      await new Promise<void>((resolve) => { waiters[view] = resolve; });
    }
    return infos[view]![index];
  };

  async function* read({ width, height, letterbox }: View, view: number): AsyncGenerator<Frame> {
    const size = width * height * 3;
    const dstStride = width * 3;
    let index = 0;
    try {
      if (!letterbox) {
        let pending: Buffer | undefined;
        let filled = 0;
        for await (const chunk of child.stdio[view + 3] as AsyncIterable<Buffer>) {
          let off = 0;
          while (off < chunk.length) {
            if (pending) {
              const take = Math.min(size - filled, chunk.length - off);
              chunk.copy(pending, filled, off, off + take);
              filled += take;
              off += take;
              if (filled === size) {
                const info = await nextInfo(view, index++);
                if (info) yield { ...info, pixels: pending };
                pending = undefined;
                filled = 0;
              }
            } else if (chunk.length - off >= size) {
              const info = await nextInfo(view, index++);
              if (info) yield { ...info, pixels: chunk.subarray(off, off + size) };
              off += size;
            } else {
              pending = Buffer.allocUnsafe(size);
              filled = chunk.length - off;
              chunk.copy(pending, 0, off, chunk.length);
              off = chunk.length;
            }
          }
        }
      } else {
        let info: Omit<Frame, "pixels"> | undefined;
        let out: Buffer | undefined;
        let pw = 0, rawSize = 0, filled = 0;
        outer: for await (const chunk of child.stdio[view + 3] as AsyncIterable<Buffer>) {
          let off = 0;
          while (off < chunk.length) {
            if (!out) {
              info = await nextInfo(view, index++);
              if (!info) break outer;
              if (info.picture.width <= 0 || info.picture.height <= 0 || info.picture.width > width || info.picture.height > height) {
                child.kill("SIGKILL");
                break outer;
              }
              pw = info.picture.width;
              rawSize = pw * info.picture.height * 3;
              if (pw === width) {
                out = Buffer.allocUnsafe(size);
                if (rawSize < size) out.fill(0, rawSize);
              } else {
                out = Buffer.alloc(size);
              }
              filled = 0;
            }
            if (pw === width) {
              const take = Math.min(rawSize - filled, chunk.length - off);
              chunk.copy(out, filled, off, off + take);
              filled += take;
              off += take;
            } else {
              const srcStride = pw * 3;
              let take = Math.min(rawSize - filled, chunk.length - off);
              while (take > 0) {
                const row = Math.floor(filled / srcStride);
                const col = filled - row * srcStride;
                const step = Math.min(srcStride - col, take);
                chunk.copy(out, row * dstStride + col, off, off + step);
                filled += step;
                off += step;
                take -= step;
              }
            }
            if (filled === rawSize) {
              yield { ...info!, pixels: out };
              out = undefined;
              info = undefined;
            }
          }
        }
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
