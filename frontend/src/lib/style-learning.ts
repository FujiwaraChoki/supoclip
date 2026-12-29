/**
 * Learn from your clips: what the API answers and the calls to it (docs/learn-from-clips.md).
 * Mirror of `backend/src/style_learning/contracts.py` and `run_view` in the repository.
 */
import { ApiRequestError, parseApiError } from "@/lib/api-error";
import type { ClipPreset } from "@/lib/clip-presets";

export const MIN_CLIPS = 3;
export const MAX_CLIPS = 20;
export const MAX_CLIP_BYTES = 300 * 1024 * 1024;

export type RunStatus = "adding" | "learning" | "ready" | "failed" | "saved" | "cancelled";
export type Mood = "look" | "found" | "odd";
export type LearnedClip = {
  id: string; filename: string; added_by: "person" | "agent"; duration_seconds: number; width: number; height: number;
  has_poster: boolean; has_video: boolean; status: "added" | "looking" | "learned" | "failed";
  note: string | null; mood: Mood | null;
  /** The style it is in, counted from 0: a guess while learning, final once the run is ready. Null = none yet. */
  group: number | null;
  style_id: string | null;
};
export type LearnedStyle = {
  id: string; position: number; name: string; settings: ClipPreset["settings"]; logo: ClipPreset["logo"];
  /** What these clips do that a preset can't, in the person's language. */
  limits: string[]; kept: boolean; preset_id: string | null;
};
export type LearningRun = {
  id: string; status: RunStatus; agent_notes: string; agent_done: boolean;
  error_code: "no_styles" | "clips_unreadable" | "learner_unavailable" | "internal" | null;
  started_at: string | null; finished_at: string | null; clips: LearnedClip[]; styles: LearnedStyle[];
};
export type LearningNote = { clip_id: string; text: string; mood: Mood; group: number | null; learned: number; total: number };
export type LearningEvent =
  | { type: "run"; run: LearningRun }
  | { type: "clip"; clip: LearnedClip }
  | { type: "clip"; removed: string }
  | ({ type: "note" } & LearningNote)
  | { type: "step"; text: string };
export type LearningAccess = { enabled: boolean; run: LearningRun | null; after: string };

const BASE = "/api/style-learning";
export const learningKeys = { of: (user: string | undefined) => ["style-learning", user ?? "anonymous"] as const };

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, { cache: "no-store", ...init });
  if (!response.ok) throw new ApiRequestError(await parseApiError(response, `Request failed (${response.status})`));
  return (response.status === 204 ? undefined : await response.json()) as T;
}
const json = (method: string, body: unknown = {}): RequestInit =>
  ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const id = encodeURIComponent;

export const NO_LEARNING: LearningAccess = { enabled: false, run: null, after: "0-0" };
/** May this account learn from its clips, and the run it has going. `after` is where to start listening from. */
export const fetchLearning = () => send<LearningAccess>("");
export const openRun = (locale: string) => send<{ run: LearningRun; after: string }>("/runs", json("POST", { locale }));
export const fetchRun = (run: string) => send<{ run: LearningRun; after: string }>(`/runs/${id(run)}`);
export const discardRun = (run: string) => send<void>(`/runs/${id(run)}`, { method: "DELETE" });
export const createLearnKey = (run: string) => send<{ key: string; expires_at: string }>(`/runs/${id(run)}/key`, json("POST"));
export const removeClip = (run: string, clip: string) => send<void>(`/runs/${id(run)}/clips/${id(clip)}`, { method: "DELETE" });
export const startLearning = (run: string) => send<{ run: LearningRun }>(`/runs/${id(run)}/start`, json("POST"));
export const updateStyle = (run: string, style: string, changes: Partial<Pick<LearnedStyle, "name" | "settings" | "logo" | "kept">>) =>
  send<{ style: LearnedStyle }>(`/runs/${id(run)}/styles/${id(style)}`, json("PATCH", changes));
export const saveStyles = (run: string) => send<{ presets: ClipPreset[] }>(`/runs/${id(run)}/save`, json("POST"));
/** What to say is changed, in plain words, on settings that aren't stored yet: the caller saves what comes back. */
export const correctSettings = (body: { settings: ClipPreset["settings"]; instruction: string; locale: string }) =>
  send<{ settings: ClipPreset["settings"]; reply: string }>("/correct", json("POST", body));
/** Tells the API that somebody sees this run in this tab, or with `gone` no longer: whoever just saw the end gets no email about it. */
export const sayWatching = (run: string, watcher: string, gone = false) =>
  send<void>(`/runs/${id(run)}/watching`, { ...json("POST", { watcher, ...(gone ? { gone } : {}) }), keepalive: true });
export const posterUrl = (run: string, clip: string) => `${BASE}/runs/${id(run)}/clips/${id(clip)}/poster`;
export const videoUrl = (run: string, clip: string) => `${BASE}/runs/${id(run)}/clips/${id(clip)}/video`;

/** Uploads one clip. XHR, because fetch can't report how far an upload is. */
export function uploadClip(run: string, file: File, onProgress?: (fraction: number) => void, signal?: AbortSignal) {
  return new Promise<LearnedClip>((resolve, reject) => {
    const request = new XMLHttpRequest();
    const abort = () => request.abort();
    request.open("POST", `${BASE}/runs/${id(run)}/clips`);
    request.upload.onprogress = (event) => event.lengthComputable && onProgress?.(event.loaded / event.total);
    request.onerror = () => reject(new Error("The upload was interrupted."));
    request.onabort = () => reject(new DOMException("Aborted", "AbortError"));
    request.onload = async () => {
      signal?.removeEventListener("abort", abort);
      const response = new Response(request.responseText, { status: request.status, headers: { "Content-Type": "application/json" } });
      if (request.status === 201) resolve(((await response.json()) as { clip: LearnedClip }).clip);
      else reject(new ApiRequestError(await parseApiError(response, `Upload failed (${request.status})`)));
    };
    if (signal?.aborted) return reject(new DOMException("Aborted", "AbortError"));
    signal?.addEventListener("abort", abort, { once: true });
    const form = new FormData();
    form.append("file", file);
    request.send(form);
  });
}

/** The run after an event. Events only repeat what is stored, so applying one twice changes nothing. */
export function applyEvent(run: LearningRun, event: LearningEvent): LearningRun {
  if (event.type === "run") return event.run;
  if (event.type === "step") return run;
  if (event.type === "note") {
    const { clip_id, text, mood, group } = event;
    return { ...run, clips: run.clips.map((clip) => (clip.id === clip_id ? { ...clip, status: "learned", note: text, mood, group } : clip)) };
  }
  if ("removed" in event) return { ...run, clips: run.clips.filter((clip) => clip.id !== event.removed) };
  const known = run.clips.some((clip) => clip.id === event.clip.id);
  return { ...run, clips: known ? run.clips.map((clip) => (clip.id === event.clip.id ? event.clip : clip)) : [...run.clips, event.clip] };
}
