import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DEFAULT_OWN_LOOK, type OwnLook } from "@/lib/own-look";
import { LookPreview } from "./look-preview";

const words = "so ten months ago I made the decision".split(" ").map((text) => ({ text }));
const draw = (look: Partial<OwnLook>, spoken = 4) =>
  render(<LookPreview look={{ ...DEFAULT_OWN_LOOK, ...look }} title="Nobody told me" words={words} spoken={spoken} />).container;

describe("LookPreview", () => {
  it("lights the word being said, in the group it is on screen with", () => {
    const captions = { ...DEFAULT_OWN_LOOK.captions, highlight: "spoken" as const, highlight_color: "#22C55E", max_words: 3 };
    const line = draw({ captions }).querySelector("p")!;
    expect(line.textContent).toBe("ago I made");
    expect([...line.querySelectorAll<HTMLElement>("span.inline-block")].map((word) => word.style.color !== "")).toEqual([false, true, false]);
  });

  it("has no title when the look has none, and no captions of its own once others were picked", () => {
    expect(draw({ title: { ...DEFAULT_OWN_LOOK.title, show: false } }).textContent).not.toContain("Nobody");
    expect(draw({ template_captions: true }).textContent).toBe("Nobody told me");
  });
});
