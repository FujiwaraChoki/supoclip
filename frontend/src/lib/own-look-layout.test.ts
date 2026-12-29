// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { withPickedCaptions } from "./fx/edit-style-request";
import { DEFAULT_EDIT_STYLE } from "./fx/core/types";
import { DEFAULT_OWN_LOOK, parseOwnLook, type OwnLook } from "./own-look";
import { captionBox, captionGroup, lookLayout } from "./own-look-layout";
import { lookFromPreset, presetFromLook } from "./clip-presets";
import { parseCreateSettings } from "./create-settings";

// Written by the backend's test, which holds it to the templates clips are really drawn with.
const looks = JSON.parse(readFileSync(path.resolve(process.cwd(), "../fleece/tests/fixtures/looks/looks.json"), "utf8")) as
  Record<string, { look: OwnLook; layout: ReturnType<typeof lookLayout> }>;

describe("the preview of a look", () => {
  it.each(Object.entries(looks))("follows the rules of the clip's templates: %s", (_name, { look, layout }) => {
    expect(parseOwnLook(look)).toEqual(look);
    expect(lookLayout(look)).toEqual(layout);
  });

  it("keeps captions clear of the apps' buttons as soon as the clip does", () => {
    const box = (position: number) => captionBox({ ...DEFAULT_OWN_LOOK.captions, position });
    expect(box(0.41)).toMatchObject({ x: 48, w: 984 });
    expect(box(0.43)).toMatchObject({ x: 130, w: 820 });
  });

  it("shows the words that are on screen together with the one being said", () => {
    const line = { ...DEFAULT_OWN_LOOK.captions, max_words: 3 };
    const words = "so ten months ago I made the decision".split(" ").map((text) => ({ text }));
    const at = (spoken: number) => { const { from, words: shown } = captionGroup(line, words, spoken); return [from, shown.map((word) => word.text).join(" ")]; };
    expect([at(0), at(4), at(7)]).toEqual([[0, "so ten months"], [3, "ago I made"], [6, "the decision"]]);
    expect(captionGroup({ ...line, font: "Archivo Black", size: 160 }, [{ text: "internationalization" }, { text: "is" }], 0).words).toHaveLength(1);
  });
});

describe("captions picked by hand", () => {
  const style = { ...DEFAULT_EDIT_STYLE, intensity: "bold" as const, look: DEFAULT_OWN_LOOK };

  it("put the look's captions away, and nothing else of it", () => {
    const picked = withPickedCaptions(style);
    expect(picked.look).toEqual({ ...DEFAULT_OWN_LOOK, template_captions: true });
    expect(withPickedCaptions(picked)).toBe(picked);
    expect(withPickedCaptions(DEFAULT_EDIT_STYLE)).toBe(DEFAULT_EDIT_STYLE);
  });

  it("stay picked in presets and in what the form remembers", () => {
    const picked = withPickedCaptions(style);
    const saved = presetFromLook({ ...lookFromPreset({ settings: {}, logo: null }), editStyle: picked });
    expect(lookFromPreset(saved).editStyle.look).toEqual(picked.look);
    expect(parseCreateSettings({ editStyle: { intensity: "bold", look: picked.look } }).editStyle?.look).toEqual(picked.look);
  });
});
