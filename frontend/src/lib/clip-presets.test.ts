import { describe, expect, it } from "vitest";

import { lookFromPreset, presetFromLook, sameLook, type PresetLook } from "./clip-presets";
import { parseCreateSettings } from "./create-settings";

const LOGO = { id: "00000000-0000-4000-8000-000000000001", x: 1, y: 0, size: 0.2, opacity: 0.8, enabled: true };
const look = (changes: Partial<PresetLook> = {}): PresetLook => ({ ...lookFromPreset({ settings: {}, logo: null }), ...changes });

describe("clip presets", () => {
  it("brings back the look it was saved from", () => {
    const show = look({
      clipLength: "long", captionTemplate: "karaoke", addSubtitles: false, fontFamily: "Inter", fontSize: 30, fontColor: "#FFCC00",
      outputFormat: "vertical_fit", includeBroll: true, cutLongPauses: false, pauseThresholdMs: "800", removeFillerWords: false,
      filteredWords: "basically, you know", logo: { ...LOGO, timing: { show_seconds: 4, hide_seconds: 8 } },
    });
    show.editStyle = { ...show.editStyle, intensity: "bold" };
    expect(lookFromPreset(presetFromLook(show))).toEqual(show);
  });

  it("tells a changed logo from formatting that makes the same clips", () => {
    const saved = look({ filteredWords: "um, like", logo: LOGO });
    expect(sameLook(saved, { ...saved, filteredWords: " UM,like, " })).toBe(true);
    expect(sameLook(saved, { ...saved, logo: { ...LOGO, enabled: false } })).toBe(false);
    expect(sameLook(saved, { ...saved, logo: null })).toBe(false);
  });
});

describe("remembered logo and preset", () => {
  it("keeps valid ones and drops malformed ones", () => {
    const preset = { id: "00000000-0000-4000-8000-000000000002", version: "2026-01-01T00:00:00Z" };
    expect(parseCreateSettings({ logo: LOGO, preset })).toEqual({ logo: LOGO, preset });
    expect(parseCreateSettings({ logo: { id: 5 }, preset: { id: preset.id } })).toEqual({});
  });
});
