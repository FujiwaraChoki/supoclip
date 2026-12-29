"use client";

import { useEffect, useSyncExternalStore } from "react";

import { fileKey, fileProblem, lengthProblem, type FileProblem } from "@/components/style-learning/clip-files";
import { ApiRequestError } from "@/lib/api-error";
import { MAX_CLIPS, uploadClip, type LearnedClip } from "@/lib/style-learning";
import { readVideoDuration } from "@/lib/video-upload";

const AT_ONCE = 3;

export type ClipUpload = {
  id: string;
  file: File;
  state: "waiting" | "uploading" | "stopped";
  /** 0 to 1. */
  progress: number;
  /** Why it stopped. Only `failed` is worth trying again. */
  problem: FileProblem | null;
};

const CODES: Record<string, FileProblem> = {
  DUPLICATE_CLIP: "duplicate", RUN_FULL: "full", CLIP_TOO_LARGE: "tooBig", NOT_A_VIDEO: "notVideo", CLIP_LENGTH: "length", NOT_AVAILABLE: "closed", RUN_MOVED_ON: "closed",
  TOO_MANY_REQUESTS: "tomorrow",
};

/** One run's files. Outside the page, so that going somewhere else in the app doesn't stop them. */
type Queue = {
  uploads: readonly ClipUpload[];
  /** Files that were left out because the run is full. */
  left: number;
};
const EMPTY: Queue = { uploads: [], left: 0 };
const queues = new Map<string, Queue>();
/** The uploads on their way, by their id. */
const running = new Map<string, AbortController>();
/** What to do with a clip that arrived, for each run. */
const arrived = new Map<string, (clip: LearnedClip) => void>();
const listeners = new Set<() => void>();

const isActive = (item: ClipUpload) => item.state !== "stopped";
/** Closing the tab is the one way left to cut them off, so the browser asks. */
const closing = (event: BeforeUnloadEvent) => event.preventDefault();

function change(run: string, next: (queue: Queue) => Queue) {
  queues.set(run, next(queues.get(run) ?? EMPTY));
  const active = [...queues.values()].some(({ uploads }) => uploads.some(isActive));
  window[active ? "addEventListener" : "removeEventListener"]("beforeunload", closing);
  listeners.forEach((listener) => listener());
}
const list = (run: string, next: (uploads: readonly ClipUpload[]) => readonly ClipUpload[]) =>
  change(run, (queue) => ({ ...queue, uploads: next(queue.uploads) }));
const patch = (run: string, id: string, changes: Partial<ClipUpload>) =>
  list(run, (uploads) => uploads.map((item) => (item.id === id ? { ...item, ...changes } : item)));
const drop = (run: string, id: string) => list(run, (uploads) => uploads.filter((item) => item.id !== id));

/** Starts what is waiting, as far as there is room. */
function next(run: string) {
  for (const item of queues.get(run)?.uploads ?? []) {
    if (running.size >= AT_ONCE) return;
    if (item.state === "waiting" && !running.has(item.id)) void send(run, item);
  }
}

async function send(run: string, { id, file }: ClipUpload) {
  const control = new AbortController();
  running.set(id, control);
  patch(run, id, { state: "uploading", progress: 0, problem: null });
  try {
    const problem = lengthProblem(await readVideoDuration(file));
    if (control.signal.aborted) return;
    if (problem) {
      patch(run, id, { state: "stopped", problem });
    } else {
      const clip = await uploadClip(run, file, (progress) => patch(run, id, { progress }), control.signal);
      arrived.get(run)?.(clip);
      drop(run, id);
    }
  } catch (error) {
    if (control.signal.aborted) return;
    const problem = (error instanceof ApiRequestError && error.code && CODES[error.code]) || "failed";
    patch(run, id, { state: "stopped", problem });
    // The run takes no more clips, so the others needn't be sent.
    if (problem === "closed") list(run, (uploads) => uploads.map((item) => (item.state === "waiting" ? { ...item, state: "stopped", problem } : item)));
  } finally {
    if (running.get(id) === control) running.delete(id);
    next(run);
  }
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

/** Sends files to a run, a few at a time. What arrived leaves this list: from then on the run has it. */
export function useClipUploads(runId: string, taken: number, onAdded: (clip: LearnedClip) => void) {
  const { uploads, left } = useSyncExternalStore(subscribe, () => queues.get(runId) ?? EMPTY, () => EMPTY);
  useEffect(() => { arrived.set(runId, onAdded); });
  const active = uploads.filter(isActive).length;

  const add = (files: File[]) => {
    const known = new Set(uploads.filter(isActive).map((item) => fileKey(item.file)));
    let room = MAX_CLIPS - taken - active;
    let leftOut = 0;
    const added: ClipUpload[] = [];
    for (const file of files) {
      let problem = fileProblem(file);
      if (!problem && known.has(fileKey(file))) problem = "duplicate";
      if (!problem && room <= 0) { leftOut += 1; continue; }
      if (!problem) { room -= 1; known.add(fileKey(file)); }
      added.push({ id: crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`, file, state: problem ? "stopped" : "waiting", progress: 0, problem });
    }
    const again = new Set(added.map((item) => fileKey(item.file)));
    // Choosing a file again replaces what was said about it before.
    change(runId, (queue) => ({
      uploads: [...queue.uploads.filter((item) => isActive(item) || !again.has(fileKey(item.file))), ...added], left: leftOut,
    }));
    next(runId);
  };
  const retry = (id: string) => { patch(runId, id, { state: "waiting", problem: null, progress: 0 }); next(runId); };
  const remove = (id: string) => {
    running.get(id)?.abort();
    running.delete(id);
    drop(runId, id);
    next(runId);
  };

  return { uploads, active, left, forgetLeft: () => change(runId, (queue) => ({ ...queue, left: 0 })), add, retry, remove };
}
