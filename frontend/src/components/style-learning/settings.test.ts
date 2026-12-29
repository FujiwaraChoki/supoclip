import { describe as group, expect, it } from "vitest";

import { DEFAULT_OWN_LOOK } from "@/lib/own-look";
import { captionSize, changedRows, changeLook, choose, colorName, describe, ideasFor, lookOf, pausesOf, placeOf, previewLook, sameSettings, type Settings } from "./settings";

const look = {
  ...DEFAULT_OWN_LOOK, pace: "fast" as const,
  captions: { ...DEFAULT_OWN_LOOK.captions, size: 84, position: 0.71, case: "lower" as const, highlight: "spoken" as const, highlight_color: "#22E36A" },
};
const learned: Settings = {
  caption_template: "default", font_options: { font_family: "Anton-Regular", font_size: 40, font_color: "#FFFFFF" },
  edit_style: { intensity: "bold", music: false, look }, output_format: "vertical", clip_length: "medium", filtered_words: ["um"],
};
const plain: Settings = { caption_template: "hormozi", output_format: "vertical_fit", clip_length: "short", cut_long_pauses: true, pause_threshold_ms: 900, edit_style: { intensity: "subtle" } };

group("changing a preset", () => {
  it("changes what was touched and keeps everything else", () => {
    const next = changeLook(learned, { captions: { color: "#FF3B30" } });
    expect(lookOf(next)!.captions).toEqual({ ...lookOf(learned)!.captions, color: "#FF3B30" });
    expect(next).toMatchObject({ caption_template: "default", filtered_words: ["um"], edit_style: { intensity: "bold", music: false } });
    // The font beside the look follows, or a clip Fleece can't draw would have the old color.
    expect(next.font_options).toEqual({ font_family: "Anton-Regular", font_size: 40, font_color: "#FF3B30" });
    expect(learned.font_options).toMatchObject({ font_color: "#FFFFFF" });
  });

  it("gives a learned value back when its own step is chosen again", () => {
    expect(captionSize(lookOf(learned)!)).toBe("large");
    const small = choose.captionSize(learned, learned, "small");
    expect(captionSize(lookOf(small)!)).toBe("small");
    expect(sameSettings(choose.captionSize(small, learned, "large"), learned)).toBe(true);
    const top = choose.place(learned, learned, "top");
    expect(placeOf(lookOf(top)!.captions.position)).toBe("top");
    expect(lookOf(choose.place(top, learned, "bottom"))!.captions.position).toBe(0.71);
    expect(lookOf(choose.capitals(choose.capitals(learned, learned, true), learned, false))!.captions.case).toBe("lower");
    const tight = choose.pauses(plain, plain, "tight");
    expect(pausesOf(tight)).toBe("tight");
    expect(choose.pauses(tight, plain, "cut")).toEqual(plain);
    expect(pausesOf(choose.pauses(plain, plain, "keep"))).toBe("keep");
  });

  it("shows the learned captions again once they are changed, after another caption style was picked", () => {
    const picked: Settings = { ...learned, edit_style: { intensity: "bold", look: { ...look, template_captions: true } } };
    expect(describe(picked).captions).toEqual([{ message: "standardCaptions" }]);
    expect(lookOf(changeLook(picked, { pace: "slow" }))!.template_captions).toBe(true);
    expect(lookOf(changeLook(picked, { captions: { color: "#FF3B30" } }))).toEqual({ ...look, captions: { ...look.captions, color: "#FF3B30" } });
  });

  it("does nothing to the look of a preset that has none", () => {
    expect(changeLook(plain, { captions: { color: "#FF3B30" } })).toBe(plain);
  });
});

group("a preset in words", () => {
  it("says what a learned look does", () => {
    const words = describe(learned);
    expect(words.captions.map((phrase) => phrase.message)).toEqual(["letters", "text", "outline", "spoken.color", "words", "place.bottom"]
      .filter((message) => message !== "outline" || look.captions.outline > 0));
    expect(words.captions[0].values).toEqual({ size: "large", letters: "lower", font: look.captions.font });
    expect(words.length).toEqual([{ message: "length.medium" }]);
    expect(describe(changeLook(learned, { title: { show: false } })).title).toEqual([{ message: "noTitle" }]);
  });

  it("finds the rows a correction changed", () => {
    expect(changedRows(learned, changeLook(learned, { captions: { highlight_color: "#3D8BFF" }, pace: "slow" }))).toEqual(["captions", "pace"]);
    expect(changedRows(learned, { ...learned, clip_length: "long" })).toEqual(["length"]);
    expect(changedRows(learned, structuredClone(learned))).toEqual([]);
  });

  it("calls colors by the names people use", () => {
    const names = { "#FFFFFF": "white", "#0B0B10": "black", "#808080": "gray", "#FF3B30": "red", "#FF8A1F": "orange", "#FFE11A": "yellow", "#22E36A": "green", "#1FD6C4": "turquoise", "#3D8BFF": "blue", "#A259FF": "purple", "#FF5FA8": "pink", "#FFC0CB": "pink" };
    for (const [hex, name] of Object.entries(names)) expect(colorName(hex), hex).toBe(name);
  });

  it("only offers ideas that would change something", () => {
    expect(ideasFor(learned)[0]).toEqual({ message: "recolor", color: "blue", other: "green" });
    expect(ideasFor(changeLook(learned, { captions: { highlight_color: "#3D8BFF" } }))[0]).toEqual({ message: "recolor", color: "green", other: "blue" });
    expect(ideasFor(plain).map((idea) => idea.message)).toEqual(["fill", "shorter"]);
    // Nothing about captions that aren't there, and nothing it does already.
    expect(ideasFor({ ...learned, add_subtitles: false }).map((idea) => idea.message)).toEqual(["addCaptions", "noTitle"]);
  });

  it("previews a preset without a look in a font it can draw", () => {
    expect(previewLook(plain, [{ id: "hormozi", font_family: "THEBOLDFONT", highlight_color: "#00FF00" }]).captions).toMatchObject({ font: "Anton", case: "upper", highlight_color: "#00FF00" });
    expect(previewLook({ font_options: { font_family: "Poppins-ExtraBold" } }).captions.font).toBe("Poppins");
  });

  it("previews the caption style picked instead of the learned captions, under the learned title", () => {
    const shown = previewLook({ ...plain, edit_style: { intensity: "bold", look: { ...look, template_captions: true } } });
    expect(shown.captions).toEqual(previewLook(plain).captions);
    expect(shown).toMatchObject({ title: look.title, pace: "fast" });
    expect(shown.template_captions).toBeUndefined();
  });
});
