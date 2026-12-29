import { vi } from "vitest";

import type { LearnedClip, LearningRun } from "@/lib/style-learning";

/** A learning run and its stream of events, for tests. */
export const clip = (id: string, changes: Partial<LearnedClip> = {}): LearnedClip => ({
  id, filename: `${id}.mp4`, added_by: "person", duration_seconds: 20, width: 1080, height: 1920, has_poster: true, has_video: true,
  status: "added", note: null, mood: null, group: null, style_id: null, ...changes,
});
export const runOf = (clips: LearnedClip[], changes: Partial<LearningRun> = {}): LearningRun => ({
  id: "run", status: "learning", agent_notes: "", agent_done: false, error_code: null, started_at: null, finished_at: null, clips, styles: [], ...changes,
});

export class FakeEventSource extends EventTarget {
  static CLOSED = 2;
  static all: FakeEventSource[] = [];
  static get open() { return FakeEventSource.all.filter(({ readyState }) => readyState !== 2); }
  readyState = 1;
  onerror: (() => void) | null = null;
  constructor(public url: string) { super(); FakeEventSource.all.push(this); }
  close = vi.fn(() => { this.readyState = 2; });
}
let last = 0;
export function emit(type: string, data: unknown, id = `100-${++last}`) {
  for (const source of FakeEventSource.open) source.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: id }));
}
