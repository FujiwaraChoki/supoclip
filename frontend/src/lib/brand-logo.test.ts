import { describe, expect, it } from "vitest";
import { DEFAULT_LOGO, logoBox, logoVisibleAt, parseLogo } from "./brand-logo";

describe("logoBox", () => {
  // The same cases as backend/tests/unit/test_brand_logo.py: the previews and the browser export must agree with the render.
  it.each([
    [{ width: 400, height: 200 }, { x: 0.94, y: 0.06, size: 0.2 }, { width: 1080, height: 1920 }, [812, 108, 216, 108]],
    [{ width: 200, height: 400 }, { x: 0, y: 1, size: 0.5 }, { width: 1920, height: 1080 }, [0, 540, 270, 540]],
    [{ width: 1024, height: 64 }, { x: 1, y: 0, size: 1 }, { width: 720, height: 1280 }, [0, 0, 720, 45]],
    [{ width: 300, height: 300 }, { x: 0.5, y: 0.5, size: 0.05 }, { width: 1080, height: 1080 }, [514, 514, 54, 54]],
  ])("places a logo like the server", (logo, placement, frame, [x, y, width, height]) => {
    expect(logoBox(logo, placement, frame)).toEqual({ x, y, width, height });
  });
});

it("keeps only a well formed stored logo", () => {
  const logo = { ...DEFAULT_LOGO, id: "00000000-0000-4000-8000-000000000001" };
  expect(parseLogo({ ...logo, extra: 1 })).toEqual(logo);
  for (const bad of [null, "x", { ...logo, id: "../x" }, { ...logo, size: 9 }, { ...logo, x: Number.NaN }, { ...logo, enabled: undefined }]) {
    expect(parseLogo(bad)).toBeNull();
  }
});

describe("intermittent logos", () => {
  const logo = { ...DEFAULT_LOGO, id: "a" };
  const timed = { ...logo, timing: { show_seconds: 3, hide_seconds: 7 } };

  it("shows from the first frame and repeats on the final clip clock", () => {
    const times = [0, 2.999, 3, 9.999, 10 - Number.EPSILON * 10, 13, 30];
    expect(times.map((at) => logoVisibleAt(timed, at))).toEqual([true, true, false, false, true, false, true]);
    expect(logoVisibleAt(logo, 5)).toBe(true);
    expect(logoVisibleAt({ ...timed, enabled: false }, 0)).toBe(false);
  });

  it("validates both durations when restoring a preset", () => {
    expect(parseLogo(timed)).toEqual(timed);
    for (const bad of [0, -1, 1.5, "3", 601, undefined]) {
      expect(parseLogo({ ...logo, timing: { show_seconds: bad, hide_seconds: 1 } })).toBeNull();
      expect(parseLogo({ ...logo, timing: { show_seconds: 1, hide_seconds: bad } })).toBeNull();
    }
  });
});
