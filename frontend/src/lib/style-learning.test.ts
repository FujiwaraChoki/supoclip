import { describe, expect, it } from "vitest";

import { lookFromPreset, presetFromLook } from "./clip-presets";
import { DEFAULT_OWN_LOOK, parseOwnLook, sameOwnLook } from "./own-look";
import { applyEvent, type LearnedClip, type LearningRun } from "./style-learning";

const clip = (id: string): LearnedClip => ({
  id, filename: `${id}.mp4`, added_by: "person", duration_seconds: 30, width: 1080, height: 1920, has_poster: true, has_video: true,
  status: "added", note: null, mood: null, group: null, style_id: null,
});
const run: LearningRun = {
  id: "run", status: "learning", agent_notes: "", agent_done: false, error_code: null, started_at: null, finished_at: null,
  clips: [clip("a"), clip("b")], styles: [],
};

describe("a learned look", () => {
  it("survives being saved in a preset and loaded into the create form", () => {
    const own = { ...DEFAULT_OWN_LOOK, pace: "fast" as const, captions: { ...DEFAULT_OWN_LOOK.captions, highlight: "spoken" as const, position: 0.7 } };
    const settings = { edit_style: { intensity: "bold", look: own } };
    const saved = presetFromLook(lookFromPreset({ settings, logo: null })).settings;
    expect(saved.edit_style).toEqual({ intensity: "bold", look: own });
  });

  it("keeps the good fields of a damaged one, and is absent when there is none", () => {
    const damaged = parseOwnLook({ captions: { size: 9000, color: "red", max_words: 2, extra: 1 }, title: 5, pace: "warp" });
    expect(damaged).toEqual({ ...DEFAULT_OWN_LOOK, captions: { ...DEFAULT_OWN_LOOK.captions, max_words: 2 } });
    expect(parseOwnLook(null)).toBeUndefined();
    expect(sameOwnLook(undefined, damaged)).toBe(false);
  });
});

describe("live updates", () => {
  it("can be applied twice, and never lose a clip", () => {
    const note = { type: "note" as const, clip_id: "b", text: "Quiet.", mood: "found" as const, group: 1, learned: 1, total: 2 };
    const once = applyEvent(run, note);
    expect(once.clips[1]).toMatchObject({ status: "learned", note: "Quiet.", group: 1 });
    expect(applyEvent(once, note)).toEqual(once);
    const added = applyEvent(applyEvent(run, { type: "clip", clip: clip("c") }), { type: "clip", clip: clip("c") });
    expect(added.clips.map((item) => item.id)).toEqual(["a", "b", "c"]);
    expect(applyEvent(added, { type: "clip", removed: "a" }).clips.map((item) => item.id)).toEqual(["b", "c"]);
  });
});
