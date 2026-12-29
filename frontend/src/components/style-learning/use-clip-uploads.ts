"use client";

import { useCallback, useEffect, useRef, useState } from "react";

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

/** Sends files to a run, a few at a time. What arrived leaves this list: from then on the run has it. */
export function useClipUploads(runId: string, taken: number, onAdded: (clip: LearnedClip) => void) {
  const [uploads, setUploads] = useState<ClipUpload[]>([]);
  /** Files that were left out because the run is full. */
  const [left, setLeft] = useState(0);
  const running = useRef(new Map<string, AbortController>());
  const added = useRef(onAdded);
  useEffect(() => { added.current = onAdded; });

  const patch = useCallback((id: string, changes: Partial<ClipUpload>) =>
    setUploads((list) => list.map((item) => (item.id === id ? { ...item, ...changes } : item))), []);

  const send = useCallback(async ({ id, file }: ClipUpload) => {
    const control = new AbortController();
    running.current.set(id, control);
    const stop = (problem: FileProblem) => { running.current.delete(id); patch(id, { state: "stopped", problem }); };
    patch(id, { state: "uploading", progress: 0, problem: null });
    try {
      const wrongLength = lengthProblem(await readVideoDuration(file));
      if (control.signal.aborted) return;
      if (wrongLength) { stop(wrongLength); return; }
      const clip = await uploadClip(runId, file, (progress) => patch(id, { progress }), control.signal);
      running.current.delete(id);
      added.current(clip);
      setUploads((list) => list.filter((item) => item.id !== id));
    } catch (error) {
      if (control.signal.aborted) return;
      stop((error instanceof ApiRequestError && error.code && CODES[error.code]) || "failed");
    }
  }, [patch, runId]);

  useEffect(() => {
    for (const item of uploads) {
      if (running.current.size >= AT_ONCE) return;
      if (item.state === "waiting" && !running.current.has(item.id)) void send(item);
    }
  }, [uploads, send]);

  useEffect(() => {
    const active = running.current;
    return () => { for (const control of active.values()) control.abort(); active.clear(); };
  }, []);

  const active = uploads.filter((item) => item.state !== "stopped").length;

  const add = (files: File[]) => {
    const known = new Set(uploads.filter((item) => item.state !== "stopped").map((item) => fileKey(item.file)));
    let room = MAX_CLIPS - taken - active;
    let leftOut = 0;
    const next: ClipUpload[] = [];
    for (const file of files) {
      let problem = fileProblem(file);
      if (!problem && known.has(fileKey(file))) problem = "duplicate";
      if (!problem && room <= 0) { leftOut += 1; continue; }
      if (!problem) { room -= 1; known.add(fileKey(file)); }
      next.push({ id: crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`, file, state: problem ? "stopped" : "waiting", progress: 0, problem });
    }
    const again = new Set(next.map((item) => fileKey(item.file)));
    // Choosing a file again replaces what was said about it before.
    setUploads((list) => [...list.filter((item) => item.state !== "stopped" || !again.has(fileKey(item.file))), ...next]);
    setLeft(leftOut);
  };
  const retry = (id: string) => patch(id, { state: "waiting", problem: null, progress: 0 });
  const remove = (id: string) => {
    running.current.get(id)?.abort();
    running.current.delete(id);
    setUploads((list) => list.filter((item) => item.id !== id));
  };

  return { uploads, active, left, forgetLeft: () => setLeft(0), add, retry, remove };
}
