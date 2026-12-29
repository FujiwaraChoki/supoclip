import { readFile, stat } from "node:fs/promises";
import type { Problem } from "../errors.ts";
import { FleeceError } from "../errors.ts";
import { ChromeGone, type CdpEvent, type Connection } from "./cdp.ts";

/** What the page is made of. Nothing else exists for it. */
export interface PageSource {
  html: string;
  /** URL path → file. */
  assets: Record<string, string>;
  /** Script that defines globalThis.__fleece. */
  runtime: string;
}

/** Output pixels, and output pixels per design pixel. */
export interface Stage { width: number; height: number; scale: number }

export interface RuntimeProblem { code: string; severity: "error" | "warning"; layer: string; message: string; fix: string }

const ORIGIN = "https://fleece.invalid";

/**
 * Pictures, fonts and styles may ask for anything, so that #answer can refuse and report it. The rest is off:
 * frames, for example, would load in a process of their own, where we don't see their requests.
 */
const POLICY = ["script", "connect", "frame", "object", "media", "manifest", "worker"].map((kind) => `${kind}-src 'none'`).join("; ") + "; base-uri 'none'; form-action 'none'";

/**
 * Chrome's clock moves this many milliseconds per frame, so little that it stands still: an animated
 * GIF shows its first frame everywhere instead of a different one in every process.
 */
const TICK = 0.001;

const ASSET_CACHE_MAX = 64;
const ASSET_CACHE_MAX_BYTES = 2 * 1024 * 1024;
const assetCache = new Map<string, { mtimeMs: number; size: number; body: string }>();

async function readAssetBase64(file: string): Promise<string> {
  const info = await stat(file);
  if (info.isFile() && info.size <= ASSET_CACHE_MAX_BYTES) {
    const cached = assetCache.get(file);
    if (cached && cached.mtimeMs === info.mtimeMs && cached.size === info.size) return cached.body;
    const body = (await readFile(file)).toString("base64");
    if (assetCache.size >= ASSET_CACHE_MAX) assetCache.delete(assetCache.keys().next().value!);
    assetCache.set(file, { mtimeMs: info.mtimeMs, size: info.size, body });
    return body;
  }
  return (await readFile(file)).toString("base64");
}

/** One document in one tab, seeked to any time and photographed with a transparent background. */
export class Page {
  /** Requests that were refused and files that could not be read. */
  readonly problems: Problem[] = [];
  /** What the runtime reported while getting ready. */
  setup: RuntimeProblem[] = [];
  /** How many pictures were taken, also of what turned out to be the same. They are what drawing costs. */
  photographs = 0;
  #connection: Connection;
  #session = "";
  #target = "";
  #source: PageSource;
  #frameControl: boolean;
  #world = 0;
  #time = 10_000;
  #loaded = false;
  #last: string | undefined;
  #still = false;
  #hasStep = false;
  #stillFrom = Infinity;
  #stillUntil = -Infinity;
  /** Nothing was drawn since the last photograph. */
  #fresh = false;
  #unlisten: () => void;

  private constructor(connection: Connection, source: PageSource, frameControl: boolean) {
    this.#connection = connection;
    this.#source = source;
    this.#frameControl = frameControl;
    this.#unlisten = connection.listen((event) => {
      if (event.sessionId === this.#session) this.#onEvent(event);
    });
  }

  static async open(connection: Connection, source: PageSource, stage: Stage, frameControl: boolean): Promise<Page> {
    const page = new Page(connection, source, frameControl);
    await page.#open(stage);
    return page;
  }

  async #open({ width, height, scale }: Stage): Promise<void> {
    this.#target = (await this.#connection.send("Target.createTarget", {
      url: "about:blank", width, height, ...(this.#frameControl ? { enableBeginFrameControl: true } : {}),
    })).targetId;
    this.#session = (await this.#connection.send("Target.attachToTarget", { targetId: this.#target, flatten: true })).sessionId;

    // The window has output pixels, the page inside it design pixels. The rest was found by looking at pictures:
    // frame control reads the size from `scale`, ordinary screenshots read it from `deviceScaleFactor`, and
    // without dontSetVisibleSize the window grows to the size of the page and the picture is stretched.
    await Promise.all([
      this.#send("Page.enable"),
      this.#send("Inspector.enable"),
      this.#send("Emulation.setDeviceMetricsOverride", {
        width: Math.ceil(width / scale - 0.01), height: Math.ceil(height / scale - 0.01),
        deviceScaleFactor: scale, scale, mobile: false, dontSetVisibleSize: true,
      }),
      this.#send("Emulation.setDefaultBackgroundColorOverride", { color: { r: 0, g: 0, b: 0, a: 0 } }),
      this.#send("Fetch.enable", { patterns: [{ urlPattern: "*" }] }),
      // Scripts of the page never run. Runtime.evaluate below is not affected.
      this.#send("Emulation.setScriptExecutionDisabled", { value: true }),
    ]);

    // Without a frame before the first navigation, about one tab in 300 never shows anything on a busy machine.
    if (this.#frameControl) for (let i = 0; i < 2; i++) await this.#beginFrame({});
    const { frameId, errorText } = await this.#send("Page.navigate", { url: `${ORIGIN}/` });
    if (errorText) throw new Error(`The overlay page did not load: ${errorText}`);
    await this.#drawUntil(() => this.#loaded);
    // An isolated world shares the document with the page but none of its JavaScript.
    this.#world = (await this.#send("Page.createIsolatedWorld", { frameId, worldName: "fleece" })).executionContextId;
    // "contents" stops Chrome from giving every animated element a layer of its own, which would be slower here
    // and drawn at the resolution of the moment it first appeared.
    this.#hasStep = Boolean(await this.#evaluate(
      `${this.#source.runtime}\n;document.documentElement.style.willChange = "contents", typeof globalThis.__fleece?.step === "function"`,
      false,
    ));

    let ready = false;
    const setup = this.#evaluate("__fleece.ready()").finally(() => { ready = true; });
    setup.catch(() => {}); // awaited below; drawing may fail first
    await this.#drawUntil(() => ready);
    this.setup = (await setup)?.problems ?? [];
  }

  /** Forgets the last picture, so that the next one is returned even if it is the same. */
  forget(): void {
    this.#last = undefined;
    this.#still = false;
    this.#stillFrom = Infinity;
    this.#stillUntil = -Infinity;
  }

  /** The picture at `seconds` as base64 PNG, or undefined if it is the same as the one before. */
  async picture(seconds: number): Promise<string | undefined> {
    if (this.#hasStep) {
      const timeMs = Math.round(seconds * 1e6) / 1e3;
      if (this.#last !== undefined && timeMs >= this.#stillFrom && timeMs < this.#stillUntil) return undefined;
      if (this.#still && this.#fresh && this.#frameControl) await this.#draw();
      if (this.#still) this.#fresh = false;
      const [changed, nextMs] = await this.#evaluate(`__fleece.step(${seconds})`, false) as [number, number];
      if (this.#last !== undefined && !changed) {
        this.#stillFrom = timeMs;
        this.#stillUntil = nextMs;
        return undefined;
      }
      if (this.#still && !(await this.#draw())) return undefined;
      const picture = await this.#photograph();
      this.#fresh = true;
      this.photographs++;
      const same = picture === this.#last;
      this.#last = picture;
      this.#still = this.#frameControl && same && nextMs <= timeMs;
      if (nextMs > timeMs) {
        this.#stillFrom = timeMs;
        this.#stillUntil = nextMs;
      } else {
        this.#stillFrom = Infinity;
        this.#stillUntil = -Infinity;
      }
      return same ? undefined : picture;
    }
    const seek = `__fleece.seek(${seconds})`;
    // A picture always costs a full one, but asking whether anything changed is cheap. Worth it once things stand still.
    if (this.#still) {
      // Up to Chrome 159 the first frame after a photograph always counts as changed, whatever the page did.
      if (this.#fresh && this.#frameControl) await this.#draw();
      this.#fresh = false;
      await this.#evaluate(`${seek}, 0`, false);
      if (!(await this.#draw())) return undefined;
    } else {
      await this.#evaluate(`${seek}, 0`, false);
    }
    const picture = await this.#photograph();
    this.#fresh = true;
    this.photographs++;
    this.#still = picture === this.#last;
    this.#last = picture;
    return this.#still ? undefined : picture;
  }

  async inspect(seconds: number): Promise<RuntimeProblem[]> {
    this.forget();
    return this.#evaluate(`__fleece.inspect(${seconds})`, false);
  }

  async close(): Promise<void> {
    this.#unlisten();
    await this.#connection.send("Target.closeTarget", { targetId: this.#target });
  }

  /** Lets Chrome draw what the page shows now. Returns false if nothing visible changed; only frame control can tell. */
  async #draw(): Promise<boolean> {
    if (this.#frameControl) return (await this.#beginFrame({})).hasDamage;
    await this.#evaluate("new Promise((done) => requestAnimationFrame(() => done(0)))");
    return true;
  }

  async #photograph(): Promise<string> {
    // The fast PNG setting writes files about a third larger in a fraction of the time.
    const settings = { format: "png", optimizeForSpeed: true };
    if (this.#frameControl) {
      const { screenshotData } = await this.#beginFrame({ screenshot: settings });
      if (!screenshotData) throw new ChromeGone("Chrome stopped drawing the page.");
      return screenshotData;
    }
    await this.#draw();
    return (await this.#send("Page.captureScreenshot", settings)).data;
  }

  #beginFrame(params: object): Promise<any> {
    this.#time += TICK;
    return this.#send("HeadlessExperimental.beginFrame", { frameTimeTicks: this.#time, interval: 1000 / 60, ...params });
  }

  /** With frame control Chrome does nothing by itself, not even finish loading, so it needs frames while we wait. */
  async #drawUntil(done: () => boolean): Promise<void> {
    while (!done()) {
      if (this.#frameControl) await this.#beginFrame({ noDisplayUpdates: true });
      // A command keeps the time limit on Chrome's answers in force, also when it never gets done.
      else await this.#send("Page.getFrameTree");
      await new Promise((resolve) => setTimeout(resolve, 4));
    }
  }

  #send(method: string, params: object = {}): Promise<any> {
    return this.#connection.send(method, params, this.#session);
  }

  async #evaluate(expression: string, awaitPromise = true): Promise<any> {
    const { result, exceptionDetails } = await this.#send("Runtime.evaluate", {
      expression, contextId: this.#world, awaitPromise, returnByValue: true,
    });
    if (exceptionDetails) {
      throw new FleeceError({
        code: "runtime-failed",
        severity: "error",
        where: "overlay",
        message: `The overlay page threw an error: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`,
        fix: "This is a bug in Fleece. Find the scene that causes it by rendering the scenes one at a time, and report it with that scene.",
      });
    }
    return result.value;
  }

  #onEvent({ method, params }: CdpEvent): void {
    if (method === "Page.loadEventFired") this.#loaded = true;
    if (method === "Inspector.targetCrashed") this.#connection.close(new ChromeGone("The tab crashed."));
    // A failure to answer means Chrome is gone, which the next command reports.
    if (method === "Fetch.requestPaused") this.#answer(params.requestId, params.request.url).catch(() => {});
  }

  async #answer(requestId: string, url: string): Promise<void> {
    const body = await this.#lookUp(url);
    if (!body) return void (await this.#send("Fetch.failRequest", { requestId, errorReason: "BlockedByClient" }));
    await this.#send("Fetch.fulfillRequest", {
      requestId,
      responseCode: 200,
      responseHeaders: [
        // Chrome recognises fonts and pictures by their content, except SVG, which could take gigabytes to draw.
        { name: "Content-Type", value: url === `${ORIGIN}/` ? "text/html; charset=utf-8" : "application/octet-stream" },
        { name: "Content-Security-Policy", value: POLICY },
      ],
      body,
    });
  }

  /** The content in base64, or undefined when there is nothing to give. */
  async #lookUp(url: string): Promise<string | undefined> {
    if (url === `${ORIGIN}/`) return Buffer.from(this.#source.html).toString("base64");
    const { origin, pathname } = new URL(url);
    const file = origin === ORIGIN && Object.hasOwn(this.#source.assets, pathname) ? this.#source.assets[pathname] : undefined;
    if (!file) {
      this.problems.push({
        code: "blocked-request",
        severity: "error",
        where: "overlay",
        message: `A scene tried to load "${url.slice(0, 200)}", which was blocked. Scenes have no network and see only their own pictures.`,
        fix: "Download the picture and pass it through an image prop.",
      });
      return undefined;
    }
    try {
      return await readAssetBase64(file);
    } catch (error) {
      this.problems.push({
        code: "missing-asset",
        severity: "error",
        where: file,
        message: `The file could not be read: ${(error as Error).message}`,
        fix: `Put the file at ${file}, or change the path in the project.`,
      });
      return undefined;
    }
  }
}
