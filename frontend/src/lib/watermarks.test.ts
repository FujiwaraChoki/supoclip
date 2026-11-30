import { describe, expect, it } from "vitest";

import {
  clampWatermark,
  draggedPosition,
  pointerPercent,
  type Watermark,
} from "./watermarks";

const base: Watermark = {
  id: "a",
  name: "Badge",
  position: "center",
  x_percent: 50,
  y_percent: 50,
  width_percent: 20,
  opacity: 1,
  rotation: 0,
};

describe("clampWatermark", () => {
  it("keeps every value inside the range the export accepts", () => {
    const clamped = clampWatermark({
      ...base,
      x_percent: 140,
      y_percent: -20,
      width_percent: 0.5,
      opacity: 0,
      rotation: 999,
    });

    expect(clamped.x_percent).toBe(100);
    expect(clamped.y_percent).toBe(0);
    expect(clamped.width_percent).toBe(2);
    expect(clamped.opacity).toBe(0.1);
    expect(clamped.rotation).toBe(180);
  });

  it("leaves an already valid watermark alone", () => {
    expect(clampWatermark(base)).toEqual(base);
  });
});

describe("pointerPercent", () => {
  const rect = { left: 100, top: 50, width: 300, height: 600 };

  it("converts a pointer to frame percentages", () => {
    expect(pointerPercent({ clientX: 250, clientY: 350 }, rect)).toEqual({ x: 50, y: 50 });
  });

  it("clamps points outside the frame", () => {
    expect(pointerPercent({ clientX: -100, clientY: 900 }, rect)).toEqual({ x: 0, y: 100 });
  });
});

describe("draggedPosition", () => {
  const rect = { left: 0, top: 0, width: 200, height: 400 };

  it("keeps the grab offset so the watermark does not jump", () => {
    expect(
      draggedPosition({ clientX: 120, clientY: 300 }, rect, { x: 10, y: 25 }),
    ).toEqual({ x: 50, y: 50 });
  });

  it("stays inside the frame", () => {
    expect(
      draggedPosition({ clientX: 500, clientY: -100 }, rect, { x: 0, y: 0 }),
    ).toEqual({ x: 100, y: 0 });
  });
});
