import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { Problem } from "../errors.ts";
import type { ResolvedLayer, ResolvedVideo } from "../types.ts";
import { withBrowser, type CaptureOptions } from "./browser.ts";
import { ChromeGone } from "./cdp.ts";
import { checkSize, cutPieces, pageProblems, pageSource, problemKey, type Film } from "./overlay.ts";
import type { Page, PageSource } from "./page.ts";
import { blankPng } from "./png.ts";

/** Transparent PNGs of the video frames nearest to `seconds`: one path per entry, in the same order. */
export async function captureFrames(video: ResolvedVideo, seconds: number[], outDir: string, options: CaptureOptions = {}): Promise<string[]> {
  return drawFrames(video, pageSource(video), seconds, outDir, options);
}

export async function drawFrames(film: Film, source: PageSource, seconds: number[], outDir: string, options: CaptureOptions): Promise<string[]> {
  await mkdir(outDir, { recursive: true });
  const numbers = seconds.map((s) => Math.min(film.frames - 1, Math.max(0, Math.round(s * film.fps))));
  const path = (frame: number): string => join(outDir, `frame-${String(frame).padStart(6, "0")}.png`);
  const pieces = cutPieces(film);
  const isVisible = (frame: number): boolean => pieces.some(({ from, to }) => frame >= from && frame < to);

  const wanted = [...new Set(numbers)];
  const visible = wanted.filter(isVisible);
  const blank = blankPng(film.width, film.height);
  for (const frame of wanted) if (!isVisible(frame)) await writeFile(path(frame), blank);
  if (visible.length) {
    await onOnePage(film, source, options, async (page) => {
      for (const frame of visible) {
        page.forget();
        const png = Buffer.from((await page.picture(frame / film.fps))!, "base64");
        checkSize(png, film);
        await writeFile(path(frame), png);
      }
    });
  }
  return numbers.map(path);
}

/** Looks at every layer at the moments when its parts have arrived, and reports what a viewer would notice. */
export async function inspectLayers(video: ResolvedVideo, options: CaptureOptions = {}): Promise<Problem[]> {
  const scenes = video.layers.filter((layer) => layer.kind === "scene");
  return inspectPage(video, pageSource(video), video.layers.flatMap(momentsToInspect), options, new Map(scenes.map((scene) => [momentsToInspect(scene)[0]!, scene.id])));
}

/** A frame of a normal scene takes a tenth of a second. One that takes this long would hold up the whole video. */
const PAINT_LIMIT_MS = 5000;
class TooSlow extends Error {}

/** `paint` has the moments at which a scene is also drawn, to see whether that can be done in a reasonable time. */
export async function inspectPage(film: Film, source: PageSource, moments: number[], options: CaptureOptions, paint = new Map<number, string>()): Promise<Problem[]> {
  const left = [...new Set(moments)].sort((a, b) => a - b);
  const problems = new Map<string, Problem>();
  const note = (problem: Problem): void => {
    // The same fault at another moment differs only in its size, and the largest counts.
    const pixels = (p?: Problem): number => Number(/(\d+) px/.exec(p?.message ?? "")?.[1] ?? -1);
    const key = problemKey(problem).replace(/\d+ px/, "");
    if (!problems.has(key) || pixels(problem) > pixels(problems.get(key))) problems.set(key, problem);
  };
  while (left.length > 0) {
    try {
      await onOnePage(film, source, options, async (page) => {
        for (; left.length > 0; left.shift()) {
          const moment = left[0]!;
          pageProblems(page, film, await page.inspect(moment)).forEach(note);
          if (paint.has(moment)) await within(PAINT_LIMIT_MS, page.picture(moment));
        }
      });
    } catch (error) {
      if (!(error instanceof TooSlow)) throw error;
      const scene = paint.get(left.shift()!)!;
      note({
        code: "scene-too-slow", severity: "error", where: `scenes.${scene}`, scene, message: `One frame of it takes longer than ${PAINT_LIMIT_MS / 1000} s to draw.`,
        fix: "Use another template, or one with fewer elements, blurs, masks and filters.",
      });
    }
  }
  return [...problems.values()];
}

async function within<T>(ms: number, work: Promise<T>): Promise<T> {
  let timer: NodeJS.Timeout;
  const limit = new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new TooSlow()), ms); });
  return Promise.race([work, limit]).finally(() => clearTimeout(timer));
}

/**
 * When everything has arrived, and halfway between two landings: a part with until="@next" is gone again
 * by the time the last one settles.
 */
export function momentsToInspect({ start, end, anchors, expanded }: Pick<ResolvedLayer, "start" | "end" | "anchors" | "expanded">): number[] {
  const FADE_OUT = 0.16;
  const last = Math.max(0, end - start - FADE_OUT);
  const landings = [...new Set([...Object.values(anchors).filter((t) => t >= 0 && t < last), last])].sort((a, b) => a - b);
  const between = landings.slice(1).map((next, i) => (landings[i]! + next) / 2);
  return [Math.min(expanded.settled, last), ...between].map((t) => start + t);
}

async function onOnePage<T>(film: Film, source: PageSource, options: CaptureOptions, work: (page: Page) => Promise<T>): Promise<T> {
  return withBrowser(options, async (openPage) => {
    try {
      return await openPage(source, film, work);
    } catch (error) {
      if (!(error instanceof ChromeGone)) throw error;
      return openPage(source, film, work);
    }
  });
}
