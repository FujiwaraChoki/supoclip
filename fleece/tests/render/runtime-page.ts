import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { findChrome } from "../../src/capture/index.ts";
import type { ResolvedVideo } from "../../src/types.ts";
import { buildDocument, runtimeSource } from "../../src/runtime/index.ts";

type Json = any;

/** A bare Chrome for testing the runtime without src/capture. Page scripts are off, as in a real render. */
export async function startChrome() {
  const profile = mkdtempSync(join(tmpdir(), "runtime-test-"));
  const child = spawn(findChrome()!.path, [...(process.env.FLEECE_NO_SANDBOX === "1" ? ["--no-sandbox"] : []), "--headless", "--disable-gpu", "--hide-scrollbars", "--force-color-profile=srgb", "--disable-lcd-text", "--font-render-hinting=none", "--disable-checker-imaging", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  const url = await new Promise<string>((resolve) => child.stderr.on("data", (d) => /ws:\/\/\S+/.exec(String(d))?.map(resolve)));
  const socket = new WebSocket(url);
  await new Promise((resolve) => (socket.onopen = resolve));
  let lastId = 0;
  const waiting = new Map<number, (m: Json) => void>();
  const listeners = new Map<string, (m: Json) => void>();
  socket.onmessage = ({ data }) => {
    const m = JSON.parse(String(data));
    if (m.id) waiting.get(m.id)!(m);
    else listeners.get(`${m.sessionId} ${m.method}`)?.(m.params);
  };
  const send = (method: string, params = {}, sessionId?: string) =>
    new Promise<Json>((resolve, reject) => {
      waiting.set(++lastId, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
      socket.send(JSON.stringify({ id: lastId, method, params, sessionId }));
    });

  async function open(video: ResolvedVideo) {
    const { html, assets } = buildDocument(video);
    const { targetId } = await send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    const call = (method: string, params = {}) => send(method, params, sessionId);
    listeners.set(`${sessionId} Fetch.requestPaused`, ({ requestId, request }) => {
      const path = new URL(request.url).pathname;
      const body = path === "/" ? Buffer.from(html) : assets[path] && readFileSync(assets[path]);
      const type = path === "/" ? "text/html" : "application/octet-stream";
      if (body) void call("Fetch.fulfillRequest", { requestId, responseCode: 200, responseHeaders: [{ name: "content-type", value: type }], body: body.toString("base64") });
      else void call("Fetch.failRequest", { requestId, errorReason: "BlockedByClient" });
    });
    const loaded = new Promise((resolve) => listeners.set(`${sessionId} Page.loadEventFired`, resolve));
    await Promise.all([call("Page.enable"), call("Fetch.enable"), call("Emulation.setScriptExecutionDisabled", { value: true })]);
    await call("Emulation.setDeviceMetricsOverride", { width: 1080, height: video.height / video.scale, deviceScaleFactor: video.scale, mobile: false });
    await call("Emulation.setDefaultBackgroundColorOverride", { color: { r: 0, g: 0, b: 0, a: 0 } });
    await call("Page.navigate", { url: "http://fleece.test/" });
    await loaded;
    const evaluate = async (expression: string): Promise<Json> => {
      const r = await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
      return r.result.value;
    };
    await evaluate(runtimeSource());
    const { problems } = await evaluate("__fleece.ready()");
    /** `find(selector)` is available in the expression; it searches every layer. */
    const at = (seconds: number, expression: string) =>
      evaluate(`{ __fleece.seek(${seconds}); const find = (s) => [...document.querySelectorAll("fleece-layer")].map((l) => l.shadowRoot.querySelector(s)).find(Boolean); (${expression}) }`);
    const screenshot = async (seconds: number): Promise<Buffer> => {
      await at(seconds, "0");
      return Buffer.from((await call("Page.captureScreenshot", { format: "png", optimizeForSpeed: true })).data, "base64");
    };
    return { problems, evaluate, at, screenshot, inspect: (seconds: number) => evaluate(`__fleece.inspect(${seconds})`), close: () => send("Target.closeTarget", { targetId }) };
  }

  async function close() {
    const gone = new Promise((resolve) => child.on("exit", resolve));
    await send("Browser.close");
    await gone;
    rmSync(profile, { recursive: true, force: true });
  }
  return { open, close };
}
