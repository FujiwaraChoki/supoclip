import { describe, expect, it, vi } from "vitest";
import { draft } from "./document.test-fixture";
import type { MotionGraphic } from "./document";
import { counterText, mappedMotionGraphics, motionAt, motionZoom } from "./motion-graphics";
import { drawEditorFrame } from "./render";

const amount: MotionGraphic = { id: "first", start: 1, end: 2, kind: "counter", text: "$100,000" };
const zoom: MotionGraphic = { ...amount, id: "last", kind: "zoom", start: 2, end: 3, text: "" };

describe("motion graphics", () => {
  it("follows repeated cuts, ignores tiny fragments and does not restart at a plain split", () => {
    const doc = {
      ...draft, motionGraphics: [amount, zoom],
      segments: [[2, 3], [1, 1.5], [1.5, 2], [0, 1.1], [1, 2]].map(([start, end], i) => ({ start, end, id: String(i) })),
    };
    const cues = mappedMotionGraphics(doc);
    expect(cues.map(c => c.id)).toEqual(["last", "first", "first"]);
    expect(cues[1]).toEqual(amount);
    expect(cues[2].start).toBeCloseTo(3.1);
    expect(motionAt(doc, 2)).toBeUndefined();
    expect(motionAt(doc, 3.7)?.text).toBe("$100,000");
    expect(motionAt(draft, 1)).toBeUndefined();
  });

  it("eases integer counters without changing units or rounding decimal labels", () => {
    expect(counterText("$100,000", 0.5)).toBe("$87,500");
    expect(counterText("+40%", 0.5)).toBe("+35%");
    expect(counterText("3.5M", 0.5)).toBe("3.5M");
    expect(counterText("2 of 3", 0.5)).toBe("2 of 3");
    expect(counterText("€40,500", 1)).toBe("€40,500");
    expect(motionZoom(zoom, 2)).toBe(1);
    expect(motionZoom(zoom, 2.5)).toBeCloseTo(1.09);
    expect(motionZoom(zoom, 3)).toBe(1);
  });

  it.each(["none", "all"] as const)("composites the graphic with text layers set to %s", mode => {
    const ctx = {
      canvas: { width: 540, height: 960 }, measureText: () => ({ width: 100 }),
      save: vi.fn(), restore: vi.fn(), clearRect: vi.fn(), fillRect: vi.fn(),
      beginPath: vi.fn(), roundRect: vi.fn(), fill: vi.fn(), translate: vi.fn(),
      scale: vi.fn(), fillText: vi.fn(), globalAlpha: 1,
    };
    const doc = { ...draft, captions: { ...draft.captions, enabled: false }, motionGraphics: [amount, zoom] };
    const frame = (time: number) => drawEditorFrame(
      ctx as unknown as CanvasRenderingContext2D, doc, 540, 960, time, vi.fn(), undefined, null, mode,
    );
    frame(0);
    expect(ctx.fillText).not.toHaveBeenCalled();
    frame(1.5);
    expect(ctx.fillText).toHaveBeenCalledWith("$100,000", 0, 0, expect.any(Number));
    frame(2.5);
    expect(ctx.scale).toHaveBeenCalledWith(1.09, 1.09);
    expect(ctx.restore.mock.calls).toHaveLength(ctx.save.mock.calls.length);
  });
});
