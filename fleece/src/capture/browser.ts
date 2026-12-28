import { availableParallelism } from "node:os";
import { FleeceError } from "../errors.ts";
import { ChromeGone } from "./cdp.ts";
import { chromeMissing, findChrome } from "./chrome.ts";
import { Page, type PageSource, type Stage } from "./page.ts";
import { FRAME_CONTROL, startChrome, type ChromeProcess } from "./process.ts";

export interface BrowserOptions {
  /** Path of a chrome-headless-shell. Default: FLEECE_CHROME, or the newest one that is installed. */
  chrome?: string;
  /** How many Chrome processes may draw at the same time. Default: half the processor threads, at most 4. */
  concurrency?: number;
  /** A Chrome that takes longer than this to answer one command counts as crashed. Default 30 s. */
  commandTimeoutMs?: number;
}

export interface Browser {
  readonly version: string;
  readonly concurrency: number;
  /**
   * Opens a document in a Chrome process of its own (several pages in one process break frame control),
   * waiting for a free one if necessary. Aborting the signal ends the wait, or kills the process.
   */
  withPage<T>(source: PageSource, stage: Stage, options: { signal?: AbortSignal; /** Called when the wait is over. */ onStart?: () => void }, use: (page: Page) => Promise<T>): Promise<T>;
  /** True when others are waiting for a Chrome. A long job then lets them in between two pieces of work. */
  crowded(): boolean;
  close(): Promise<void>;
}

export async function openBrowser(options: BrowserOptions = {}): Promise<Browser> {
  return createBrowser(options, FRAME_CONTROL);
}

/** `frameControl: false` is what macOS gets; tests use it to compare both ways of capturing. */
export async function createBrowser(options: BrowserOptions, frameControl: boolean): Promise<Browser> {
  const chrome = findChrome(options.chrome);
  if (!chrome) throw chromeMissing(options.chrome);
  const concurrency = Math.max(1, Math.floor(options.concurrency ?? Math.min(4, availableParallelism() / 2)));
  const start = (): Promise<ChromeProcess> => startChrome(chrome.path, options.commandTimeoutMs ?? 30_000, frameControl);

  const running = new Set<ChromeProcess>();
  const idle: ChromeProcess[] = [];
  const waiting: (() => void)[] = [];
  let busy = 0;
  let closed = false;

  const first = await start();
  running.add(first);
  idle.push(first);

  async function stop(chrome: ChromeProcess, reason?: Error): Promise<void> {
    await chrome.stop(reason);
    running.delete(chrome);
  }

  async function takeChrome(): Promise<ChromeProcess> {
    const warm = idle.pop();
    if (warm) return warm;
    const fresh = await start();
    running.add(fresh);
    return fresh;
  }

  /** Takes over the place of the next one that finishes. */
  const waitForPlace = (signal?: AbortSignal): Promise<void> => new Promise((resolve, reject) => {
    const enter = (): void => {
      signal?.removeEventListener("abort", giveUp);
      resolve();
    };
    const giveUp = (): void => {
      waiting.splice(waiting.indexOf(enter), 1);
      reject(signal!.reason);
    };
    waiting.push(enter);
    signal?.addEventListener("abort", giveUp, { once: true });
  });

  const withPage: Browser["withPage"] = async (source, stage, { signal, onStart }, use) => {
    signal?.throwIfAborted();
    if (busy < concurrency) busy++;
    else await waitForPlace(signal);
    try {
      onStart?.();
      signal?.throwIfAborted();
      if (closed) throw new Error("This browser is closed.");
      const chrome = await takeChrome();
      const onAbort = (): void => void stop(chrome, signal!.reason);
      signal?.addEventListener("abort", onAbort, { once: true });
      try {
        signal?.throwIfAborted();
        const page = await Page.open(chrome.connection, source, stage, frameControl);
        const result = await use(page);
        await page.close();
        if (closed) await stop(chrome);
        else idle.push(chrome);
        return result;
      } catch (error) {
        await stop(chrome);
        throw error;
      } finally {
        signal?.removeEventListener("abort", onAbort);
      }
    } finally {
      const next = waiting.shift();
      if (next) next();
      else busy--;
    }
  };

  async function close(): Promise<void> {
    closed = true;
    idle.length = 0;
    await Promise.all([...running].map((chrome) => stop(chrome)));
  }

  return { version: chrome.version, concurrency, withPage, crowded: () => waiting.length > 0, close };
}

export interface CaptureOptions extends BrowserOptions {
  /** A browser to reuse. Without it, one is opened with these options and closed at the end. */
  browser?: Browser;
  signal?: AbortSignal;
  /** Limit for the whole job, from the moment it has a Chrome. Default 10 minutes. */
  timeoutMs?: number;
}

type OpenPage = <T>(source: PageSource, stage: Stage, use: (page: Page) => Promise<T>) => Promise<T>;

/** Runs `work` with a browser. `openPage` obeys the caller's signal and the time limit, and `stop` ends everything it has open. */
export async function withBrowser<T>(options: CaptureOptions, work: (openPage: OpenPage, browser: Browser, stop: (reason: unknown) => void) => Promise<T>): Promise<T> {
  const limit = options.timeoutMs ?? 600_000;
  const stop = new AbortController();
  let timer: NodeJS.Timeout | undefined;
  const onStart = (): void => void (timer ??= setTimeout(() => stop.abort(new FleeceError({
    code: "capture-timeout",
    severity: "error",
    where: "overlay",
    message: `Drawing the overlay took longer than ${limit / 1000} s and was stopped.`,
    fix: "Render a shorter video or fewer scenes at once, or raise timeoutMs.",
  })), limit));
  const signal = options.signal ? AbortSignal.any([options.signal, stop.signal]) : stop.signal;
  let own: Browser | undefined;
  try {
    signal.throwIfAborted();
    const browser = options.browser ?? (own = await openBrowser(options));
    return await work((source, stage, use) => browser.withPage(source, stage, { signal, onStart }, use), browser, (reason) => stop.abort(reason));
  } catch (error) {
    if (!(error instanceof ChromeGone)) throw error;
    throw new FleeceError({
      code: "chrome-crashed",
      severity: "error",
      where: "overlay",
      message: `Chrome crashed twice while drawing the same part of the overlay. ${error.message}`,
      fix: "Give the machine more free memory or lower concurrency. If it always happens, remove scenes one at a time to find the one that causes it.",
    });
  } finally {
    clearTimeout(timer);
    await own?.close();
  }
}
