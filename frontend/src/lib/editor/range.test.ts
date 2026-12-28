import { expect, it } from "vitest";
import {
  captionKey, editDuration, locate, mappedWords, MAX_SEGMENTS, splitSegment,
  timecode, trimSegment, type EditDocument,
} from "./document";
import { draft } from "./document.test-fixture";
import { editRange, markedRange } from "./range";

const sequence: EditDocument = {
  ...draft,
  segments: [
    { id: "second", start: 1, end: 2 },
    { id: "first", start: 0, end: 1 },
    { id: "repeat", start: 1, end: 2 },
  ],
};

it("keeps only the selected output interval, including reversed marks and repeated footage", () => {
  const range = markedRange(2.5, 0.25, 3);
  const kept = editRange(sequence, range, "keep");
  expect(kept).toEqual({
    ...sequence,
    segments: [
      { id: "second", start: 1.25, end: 2 },
      { id: "first", start: 0, end: 1 },
      { id: "repeat", start: 1, end: 1.5 },
    ],
  });
  expect(editRange(sequence, range, "remove")).toEqual({
    ...sequence,
    segments: [{ id: "second", start: 1, end: 1.25 }, { id: "repeat", start: 1.5, end: 2 }],
  });
  expect(editDuration(sequence)).toBe(3);
});

it("cuts a hole without moving source words or losing placement on the right", () => {
  const captions = { ...draft.captions, wordsPerLine: 1 };
  const placement = { x: 0.2, y: 0, scale: 1.5 };
  const doc = { ...draft, captions, captionTransforms: { [captionKey(draft, [draft.words[2]])]: placement } };
  const cut = editRange(doc, { start: 0.5, end: 2 }, "remove");
  if (typeof cut === "string") throw new Error(cut);
  expect(cut.segments[0]).toEqual({ id: "s", start: 0, end: 0.5 });
  expect(cut.segments[1].id).not.toEqual("s");
  expect(cut.words).toBe(doc.words);
  const words = mappedWords(cut);
  expect(words.map(w => [w.text, w.start])).toEqual([["Hello", 0], ["today", 0.5]]);
  expect(cut.captionTransforms?.[captionKey(cut, [words[1]])]).toEqual(placement);
});

it("handles the last seekable instant, empty selections and minimum durations", () => {
  expect(markedRange(2.999, 1, 3)).toEqual({ start: 1, end: 3 });
  expect(editRange(draft, { start: 0, end: 3 }, "remove")).toBe(draft);
  expect(editRange(draft, { start: 2, end: 2 }, "keep")).toBe(draft);
  expect(editRange(draft, { start: 0.02, end: 1 }, "remove")).toBe("tooShort");
  expect(editRange(sequence, { start: 0.99, end: 1.75 }, "keep")).toBe("tooShort");
  expect(editRange(draft, { start: 2.96, end: 3 }, "keep")).toMatchObject({
    segments: [{ start: 2.96, end: 3 }],
  });
});

it("prevents splits and cuts that would produce unsavable drafts", () => {
  const doc = { ...draft, segments: Array.from({ length: MAX_SEGMENTS }, (_, i) => ({
    id: String(i), start: 0, end: 3,
  })) };
  expect(splitSegment(doc, 0, 1)).toBe(doc);
  expect(editRange(doc, { start: 1, end: 2 }, "remove")).toBe("tooMany");
  expect(splitSegment(draft, 0, 2.96).segments).toHaveLength(2);
});

it("clamps only the edge being edited and handles rounding around cuts and minutes", () => {
  expect(trimSegment(sequence, "second", "start", 9, 3).segments[0]).toMatchObject({ start: 1.96, end: 2 });
  expect(trimSegment(sequence, "second", "end", 0, 3).segments[0]).toMatchObject({ start: 1, end: 1.04 });
  expect(locate(sequence, 0.999999)).toEqual({ index: 1, source: 0 });
  expect(timecode(59.999)).toBe("1:00.00");
});

it("keeps placement when a cut removes the first word of a caption, local to its occurrence", () => {
  const repeated = {
    ...draft,
    segments: [...draft.segments, { id: "again", start: 0, end: 3 }],
    captions: { ...draft.captions, wordsPerLine: 3 },
  };
  const placement = { x: 0.15, y: -0.1, scale: 1.3 };
  const doc = { ...repeated, captionTransforms: { [captionKey(repeated, draft.words)]: placement } };
  for (const [mode, range] of [
    ["keep", { start: 1, end: 3 }],
    ["remove", { start: 0, end: 1 }],
  ] as const) {
    const edited = editRange(doc, range, mode);
    if (typeof edited === "string") throw new Error(edited);
    const words = mappedWords(edited);
    expect(words[0].id).toBe("b");
    expect(edited.captionTransforms).toEqual({ [captionKey(edited, words)]: placement });
  }
});
