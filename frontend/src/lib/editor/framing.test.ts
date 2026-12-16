import { expect, it } from "vitest";
import { dragCrop, movableFrame, renderSegments, segmentFraming, setCrop, splitSegment, usesLayout } from "./document";
import { draft } from "./document.test-fixture";
import { editRange } from "./range";

it("a drag moves the camera even when the starting layout exactly fills the output", () => {
  const box = { width: 270, height: 480 };
  const auto = { ...draft.framing, fit: "auto" as const };
  const left = dragCrop(auto, { width: 1920, height: 1080 }, box, -80, 0);
  expect(left.fit).toBe("cover");
  expect(left.x).toBeGreaterThan(.5);
  expect(left.zoom).toBe(1);
  const down = dragCrop(auto, box, box, 0, 22);
  expect(down.zoom).toBeGreaterThan(1);
  expect(down.y).toBeLessThan(.5);
});

it("crops survive splits and range edits, while the rest of the clip keeps its generated framing", () => {
  const doc = splitSegment({ ...draft, framing: { ...draft.framing, fit: "auto" } }, 0, 1);
  const adjusted = setCrop(doc, 1, { fit: "cover", x: 0.9 });
  expect(segmentFraming(adjusted, adjusted.segments[0])).toEqual(doc.framing);
  const split = splitSegment(adjusted, 1, 2);
  expect(renderSegments(split.segments)).toHaveLength(1);
  expect(renderSegments(split.segments, true)).toHaveLength(2);
  const cut = editRange(split, { start: .5, end: 2.5 }, "keep");
  if (typeof cut === "string") throw new Error(cut);
  expect(cut.segments.map(s => segmentFraming(cut, s).x)).toEqual([.5, .9, .9]);
  expect(cut.segments.map(s => usesLayout(cut, s, { hasLayout: true }))).toEqual([true, false, false]);
  const applied = setCrop(cut, 1, {}, true);
  expect(applied.framing.x).toBe(.9);
  expect(applied.segments.every(s => !s.crop)).toBe(true);
});

it("uses the visible fit on non-vertical frames and makes both position sliders effective", () => {
  const frame = { ...draft.framing, fit: "auto" as const, aspect: "square" as const };
  const box = { width: 1080, height: 1080 };
  const source = { width: 1920, height: 1080 };
  expect(movableFrame(frame, source, box, true)).toEqual({ fit: "contain", zoom: 1.15 });
  expect(movableFrame(frame, source, box, false)).toEqual({ fit: "contain", zoom: 1 });
  const drag = dragCrop(frame, source, box, 0, 80);
  expect(drag.fit).toBe("contain");
  expect(drag.y).toBeGreaterThan(frame.y);
});
