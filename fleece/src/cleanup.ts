/** Nothing may outlive this process: no browser, no FFmpeg and no temporary file, also when a signal ends it. */
import { rmSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

const waiting = new Set<() => void>();
const SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP"] as const;
let watching = false;

/** Runs `cleanUp` if this process ends before the returned function is called. It has to finish at once. */
export function onProcessEnd(cleanUp: () => void): () => void {
  waiting.add(cleanUp);
  watchSignals();
  return () => {
    waiting.delete(cleanUp);
    watchSignals();
  };
}

/** A temporary folder that is gone when `use` is done, however it ends. */
export async function withScratch<T>(name: string, use: (dir: string) => Promise<T>): Promise<T> {
  const dir = await mkdtemp(join(tmpdir(), `fleece-${name}-`));
  const forget = onProcessEnd(() => rmSync(dir, { recursive: true, force: true }));
  try {
    return await use(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
    forget();
  }
}

function cleanUpAll(): void {
  // The last one first: a program is stopped before the folder it writes to goes.
  for (const cleanUp of [...waiting].reverse()) cleanUp();
  waiting.clear();
}

function onSignal(signal: NodeJS.Signals): void {
  // A host with its own handler decides what the signal means. If it exits, the "exit" listener cleans up.
  if (process.listenerCount(signal) > 1) return;
  cleanUpAll();
  watchSignals();
  process.kill(process.pid, signal);
}

function watchSignals(): void {
  if (watching === waiting.size > 0) return;
  watching = !watching;
  if (watching) {
    process.on("exit", cleanUpAll);
    for (const signal of SIGNALS) process.on(signal, onSignal);
  } else {
    process.off("exit", cleanUpAll);
    for (const signal of SIGNALS) process.off(signal, onSignal);
  }
}
