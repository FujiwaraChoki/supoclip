import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Readable, Writable } from "node:stream";
import { onProcessEnd } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import { ChromeGone, Connection } from "./cdp.ts";

/** Chrome for macOS has no begin-frame control, so there frames come from ordinary screenshots. */
export const FRAME_CONTROL = process.platform !== "darwin";

export interface ChromeProcess {
  connection: Connection;
  /** Kills Chrome with all its children and removes its files. Calls in flight fail with `reason`. */
  stop(reason?: Error): Promise<void>;
}

const FLAGS = [
  "--remote-debugging-pipe",
  "--no-first-run",
  "--disable-gpu",
  "--mute-audio",
  "--hide-scrollbars",
  // Nothing may reach the network, not even to look up a name. Requests are answered before they get this far.
  "--host-resolver-rules=MAP * ~NOTFOUND",
  "--disable-background-networking",
  "--disable-component-update",
  "--disable-sync",
  "--disable-breakpad",
  // The same pixels everywhere: no screen scale, no screen profile, no subpixel text, no hinting that depends on the system.
  "--force-device-scale-factor=1",
  "--force-color-profile=srgb",
  "--disable-lcd-text",
  "--font-render-hinting=none",
  // Repainting only the changed part of a tile leaves edges that depend on what was there before.
  "--disable-partial-raster",
  // Pictures are decoded before the frame is drawn, not some frames later.
  "--disable-checker-imaging",
  "--disable-threaded-animation",
  "--disable-threaded-scrolling",
  // Docker gives /dev/shm 64 MB, which a few frames fill.
  "--disable-dev-shm-usage",
];
const FRAME_CONTROL_FLAGS = ["--enable-begin-frame-control", "--run-all-compositor-stages-before-draw"];
/** Without it, ordinary screenshots wait for a screen that refreshes 60 times a second. */
const SCREENSHOT_FLAGS = ["--disable-frame-rate-limit"];

/** What Chrome gets to see of our environment. Keys and tokens of the host program stay out. */
const PASSED_ON = ["PATH", "HOME", "LANG", "LC_ALL", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_DIRS", "FONTCONFIG_PATH", "FONTCONFIG_FILE", "LD_LIBRARY_PATH", "SystemRoot"];

export async function startChrome(path: string, commandTimeoutMs: number, frameControl: boolean): Promise<ChromeProcess> {
  const home = mkdtempSync(join(tmpdir(), "fleece-chrome-"));
  const env = Object.fromEntries(PASSED_ON.flatMap((name) => (process.env[name] === undefined ? [] : [[name, process.env[name]]])));
  const child = spawn(path, [
    ...FLAGS,
    ...(frameControl ? FRAME_CONTROL_FLAGS : SCREENSHOT_FLAGS),
    ...(process.env.FLEECE_NO_SANDBOX === "1" ? ["--no-sandbox"] : []),
    `--user-data-dir=${home}`,
    // A process group of its own, so that one signal reaches the whole tree.
  ], { detached: true, stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"], env: { ...env, TMPDIR: home } });

  let log = "";
  child.stderr!.on("data", (chunk) => { log = (log + chunk).slice(-4000); });
  const connection = new Connection(child.stdio[3] as Writable, child.stdio[4] as Readable, commandTimeoutMs);

  let running = child.pid !== undefined;
  const kill = (): void => {
    if (!running) return;
    try {
      process.kill(-child.pid!, "SIGKILL");
    } catch {
      child.kill("SIGKILL"); // Windows has no process groups
    }
  };
  const cleanUpNow = (): void => {
    kill();
    rmSync(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 });
  };
  const exited = new Promise<void>((resolve) => {
    child.on("error", (error) => {
      connection.close(new ChromeGone(`Chrome could not be started: ${error.message}`));
      resolve();
    });
    child.on("exit", (code, signal) => {
      kill(); // its children, if it went first
      running = false;
      connection.close(new ChromeGone(`Chrome quit (${signal ?? `exit code ${code}`}).`));
      resolve();
    });
  });
  const forget = onProcessEnd(cleanUpNow);

  const stop = async (reason: Error = new ChromeGone("Chrome was closed.")): Promise<void> => {
    connection.close(reason);
    kill();
    await exited;
    await rm(home, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 });
    forget();
  };

  try {
    await connection.send("Browser.getVersion");
  } catch (error) {
    await stop();
    throw startError(log, (error as Error).message);
  }
  return { connection, stop };
}

function startError(log: string, reason: string): FleeceError {
  const lines = log.trim().split("\n");
  const said = lines.filter((line) => /FATAL|error while loading|sandbox/i.test(line)).concat(lines.slice(-2))[0];
  const library = /error while loading shared libraries: ([^:\s]+)/.exec(log)?.[1];
  const sandbox = /sandbox/i.test(log), root = /running as root/i.test(log);
  return new FleeceError({
    code: "chrome-not-starting",
    severity: "error",
    where: "chrome",
    message: `${reason}${said ? ` It said: ${said}` : ""}`,
    fix: library
      ? `Install the system package that contains ${library}.`
      : sandbox
        ? `${root ? "Run as another user" : "Allow unprivileged user namespaces for Chrome"}, or, inside a container that is already isolated, set FLEECE_NO_SANDBOX=1.`
        : "Run the same chrome-headless-shell with --version to see what is wrong, or install a new one and set FLEECE_CHROME to it.",
  });
}
