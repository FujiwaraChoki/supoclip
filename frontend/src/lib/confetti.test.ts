import { afterEach, describe, expect, it, vi } from "vitest";

import { celebrate } from "./confetti";

afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ""; });

describe("celebrate", () => {
  it("draws over the page without catching clicks, then cleans up", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ scale() {}, clearRect() {}, save() {}, restore() {}, translate() {}, rotate() {}, fillRect() {}, beginPath() {}, arc() {}, fill() {} } as never);
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => { frames.push(callback); return frames.length; });
    celebrate({ x: 10, y: 10 });
    const canvas = document.querySelector("canvas")!;
    expect(canvas.style.pointerEvents).toBe("none");
    expect(canvas).toHaveAttribute("aria-hidden", "true");
    frames.shift()!(performance.now() + 10_000);
    expect(document.querySelector("canvas")).toBeNull();
    vi.unstubAllGlobals();
  });

  it("throws round dots in black, white and gray, with an edge around the light ones", () => {
    const fills = new Set<string>();
    let rects = 0, edges = 0;
    const pen = { scale() {}, clearRect() {}, save() {}, restore() {}, translate() {}, rotate() {}, fillRect() { rects += 1; }, beginPath() {}, arc() {}, fill() { fills.add(String(this.fillStyle)); }, stroke() { edges += 1; }, fillStyle: "" };
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(pen as never);
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => { frames.push(callback); return frames.length; });
    celebrate({ x: 10, y: 10 }, "dots");
    frames.shift()!(performance.now() + 100);
    expect(rects).toBe(0);
    expect(edges).toBeGreaterThan(0);
    expect(fills.size).toBeGreaterThan(2);
    for (const fill of fills) {
      const [r, g, b] = [1, 3, 5].map((at) => parseInt(fill.slice(at, at + 2), 16));
      expect(Math.max(r, g, b) - Math.min(r, g, b), fill).toBeLessThan(16);
    }
    vi.unstubAllGlobals();
  });

  it("does nothing for people who asked for less motion", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    celebrate();
    expect(document.querySelector("canvas")).toBeNull();
    vi.unstubAllGlobals();
  });
});
