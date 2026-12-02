import { describe, expect, it } from "vitest";

import { watermarkPreviewStyle } from "./campaigns";

describe("watermarkPreviewStyle", () => {
  it("computes corner and centered anchor percentages", () => {
    expect(watermarkPreviewStyle("top-left", 0.8, 0.2, 54, 96)).toMatchObject({
      width: "20%",
      opacity: 0.8,
      top: "5%",
      left: "5%",
    });

    expect(watermarkPreviewStyle("bottom-right", 0.5, 0.15, 108, 192)).toMatchObject({
      width: "15%",
      opacity: 0.5,
      bottom: "10%",
      right: "10%",
    });

    expect(watermarkPreviewStyle("top-center", 0.9, 0.25, 48, 96)).toMatchObject({
      top: "5%",
      left: "50%",
      transform: "translateX(-50%)",
    });
  });
});
