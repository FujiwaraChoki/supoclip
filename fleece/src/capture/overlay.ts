import type { Problem } from "../errors.ts";
import type { ResolvedVideo } from "../types.ts";
import { buildDocument, runtimeSource } from "../runtime/index.ts";
import { withBrowser, type CaptureOptions } from "./browser.ts";
import { captionPlan, type CapturePlan, type Strip } from "./captions.ts";
import { ChromeGone } from "./cdp.ts";
import { PngMovie, type Stored } from "./mov.ts";
import type { Page, PageSource, RuntimeProblem } from "./page.ts";
import { blankPng, pngSize, usedRows } from "./png.ts";

export interface OverlayOptions extends CaptureOptions {
  /** Allow the internal compositor to read a shorter video track with placement metadata. */
  compact?: boolean;
  /** Called as pictures get ready, with the number of finished frames out of all frames. */
  onProgress?: (done: number, total: number) => void;
}

export interface OverlayResult {
  frames: number;
  /** Frames that got a picture of their own, frames without any layer, and frames that repeat the one before. */
  drawn: number;
  blank: number;
  reused: number;
  ms: number;
  /** Blocked requests, missing files, and what the runtime noticed while getting ready. */
  problems: Problem[];
}

/** What capturing needs to know about a video. */
export type Film = Pick<ResolvedVideo, "width" | "height" | "scale" | "fps" | "frames"> & {
  layers: Pick<ResolvedVideo["layers"][number], "id" | "kind" | "start" | "end">[];
};

/** Frames that one process draws in one go, and that are drawn again if it crashes. */
const PIECE = 90;
/** A process takes about as long to start as this many frames take to draw. */
const WORTH_A_PROCESS = 60;

/** Draws all layers of `video` into `out`, a MOV of PNG pictures with alpha and exactly `video.frames` frames. */
export async function captureOverlay(video: ResolvedVideo, out: string, options: OverlayOptions = {}): Promise<OverlayResult> {
  return drawOverlay(video, pageSource(video), out, options, options.compact ? captionPlan(video) : undefined);
}

export function pageSource(video: ResolvedVideo): PageSource {
  return { ...buildDocument(video), runtime: runtimeSource() };
}

export async function drawOverlay(film: Film, source: PageSource, out: string, options: OverlayOptions, plan?: CapturePlan): Promise<OverlayResult> {
  const started = performance.now();
  const movie = await PngMovie.create(out);
  try {
    const blank = await movie.store(blankPng(film.width, film.height), { top: film.height, bottom: 0 });
    const pictures = new Array<Stored>(film.frames).fill(blank);
    const strip = plan?.strip;
    const pieces = cutPieces(film, strip && plan?.narrow);
    // Serve each window size in one go so a page stays warm across scene changes.
    if (strip) pieces.sort((a, b) => Number(!!a.narrow) - Number(!!b.narrow));
    const cropped = strip && { ...source, runtime: `${source.runtime}\ndocument.body.style.top = "-${strip.top / film.scale}px";` };
    const active = pieces.reduce((sum, piece) => sum + piece.to - piece.from, 0);
    const counts = { frames: film.frames, drawn: 0, blank: film.frames - active, reused: 0 };
    const problems = new Map<string, Problem>();
    if (active) {
      await withBrowser(options, async (openPage, browser, stop) => {
        const drawPiece = async (page: Page, piece: Piece): Promise<boolean> => {
          const mine = await draw(page, piece, film, movie, plan?.repeat, piece.narrow ? strip : undefined);
          if (!mine) {
            // A glyph reached the edge. Retry this piece at full height and keep the rest of the job there.
            piece.narrow = false;
            for (const next of pieces) next.narrow = false;
            return false;
          }
          mine.pictures.forEach((picture, i) => { pictures[piece.from + i] = picture; });
          counts.drawn += mine.drawn;
          counts.reused += mine.pictures.length - mine.drawn;
          for (const problem of pageProblems(page, film)) problems.set(problemKey(problem), problem);
          options.onProgress?.(counts.blank + counts.drawn + counts.reused, film.frames);
          return true;
        };
        const workFrames = active - (plan?.repeat.reduce((sum, n) => sum + n, 0) ?? 0);
        const workers = Math.min(browser.concurrency, Math.max(1, Math.ceil(workFrames / WORTH_A_PROCESS)), pieces.length);
        const failed = new Set<Piece>();
        let failure: { error: unknown } | undefined;
        const work = async (): Promise<void> => {
          let piece = pieces.shift();
          while (piece) {
            try {
              const narrow = piece.narrow;
              await openPage(narrow ? cropped! : source, narrow ? { ...film, height: strip!.height } : film, async (page) => {
                do {
                  if (!await drawPiece(page, piece!)) return;
                  piece = pieces.shift();
                } while (piece && piece.narrow === narrow && !browser.crowded());
              });
            } catch (error) {
              // A crashed Chrome gets one more try per piece, in a fresh process.
              if (error instanceof ChromeGone && piece && !failed.has(piece)) {
                failed.add(piece);
                continue;
              }
              failure ??= { error };
              stop(error);
              throw error;
            }
          }
        };
        await Promise.allSettled(Array.from({ length: workers }, work));
        // The others are only echoes of stopping.
        if (failure) throw failure.error;
      });
    }
    await movie.finish(pictures, film.width, film.height, film.fps, strip && { strip, blank });
    return { ...counts, ms: Math.round(performance.now() - started), problems: [...problems.values()] };
  } catch (error) {
    await movie.discard();
    throw error;
  }
}

/** Draws one piece. Nothing outside changes until it is complete, so it can be repeated. */
async function draw(page: Page, { from, to }: Piece, film: Film, movie: PngMovie, repeat?: Uint8Array, strip?: Strip): Promise<{ pictures: Stored[]; drawn: number } | undefined> {
  const pictures: Stored[] = [];
  let drawn = 0;
  page.forget();
  for (let frame = from; frame < to; frame++) {
    const picture = frame > from && repeat?.[frame] ? undefined : await page.picture(frame / film.fps);
    if (picture === undefined) {
      pictures.push(pictures.at(-1)!);
      continue;
    }
    const png = Buffer.from(picture, "base64");
    if (!drawn++) checkSize(png, { width: film.width, height: strip?.height ?? film.height });
    const rows = await usedRows(png);
    if (strip && rows.bottom > rows.top) {
      if ((strip.top > 0 && rows.top < 4) || (strip.top + strip.height < film.height && rows.bottom > strip.height - 4)) return;
      rows.top += strip.top;
      rows.bottom += strip.top;
    }
    const stored = await movie.store(png, rows);
    if (strip) stored.narrow = true;
    pictures.push(stored);
  }
  return { pictures, drawn };
}

export interface Piece { from: number; to: number; narrow?: boolean }

/** The frames on which some layer is visible, as pieces of at most PIECE frames. */
export function cutPieces(film: Film, narrow?: Uint8Array): Piece[] {
  const visible = new Uint8Array(film.frames);
  // The page rounds times to microseconds, so a frame that close to an edge counts as visible.
  const slack = 1e-6;
  for (const { start, end } of film.layers) {
    const first = Math.max(0, Math.ceil((start - slack) * film.fps));
    const last = Math.min(film.frames - 1, Math.floor((end + slack) * film.fps));
    if (last >= first) visible.fill(1, first, last + 1);
  }
  const pieces: Piece[] = [];
  for (let from = visible.indexOf(1); from >= 0; from = visible.indexOf(1, from)) {
    let to = from;
    while (to < from + PIECE && visible[to] && narrow?.[to] === narrow?.[from]) to++;
    pieces.push({ from, to, ...(narrow?.[from] ? { narrow: true } : {}) });
    from = to;
  }
  return pieces;
}

export function checkSize(png: Buffer, film: Pick<Film, "width" | "height">): void {
  const { width, height } = pngSize(png);
  if (width !== film.width || height !== film.height)
    throw new Error(`Chrome drew ${width}x${height} pixels instead of ${film.width}x${film.height}.`);
}

/** The page's own problems, in the form everyone else reads. */
export function pageProblems(page: Page, film: Film, found: RuntimeProblem[] = []): Problem[] {
  return [...page.problems, ...[...page.setup, ...found].map(({ layer, ...problem }): Problem => {
    const isScene = film.layers.some(({ id, kind }) => id === layer && kind === "scene");
    return isScene ? { ...problem, where: `scenes.${layer}`, scene: layer } : { ...problem, where: `captions.${layer}` };
  })];
}

export const problemKey = (p: Problem): string => `${p.code} ${p.where} ${p.message}`;
