import { describe, expect, it } from "vitest";
import {
  activeWordIdAt,
  activeWordIndex,
  beyondFootage,
  captionAt,
  captionGroups,
  captionPhraseAt,
  editDuration,
  frameRect,
  framingRoom,
  locate,
  manualFraming,
  mappedWords,
  outputSize,
  outputTime,
  replaceWords,
  replaceCaptionGroup,
  captionKey,
  captionTransform,
  setCaptionVisualSize,
  renderSegments,
  splitSegment,
  trimSegment,
  usesGeneratedLayout,
} from "./document";
import { draft } from "./document.test-fixture";

it("keeps placements local to a caption occurrence across splits and repeated footage", () => {
  const doc = { ...draft, captions: { ...draft.captions, wordsPerLine: 1 }, segments: [{ id: "s", start: 0, end: 3 }, { id: "repeat", start: 0, end: 3 }] };
  const groups = captionGroups(mappedWords(doc), 1);
  const key = captionKey(doc, groups[0]);
  const placed = { ...doc, captionTransforms: { [key]: { x: .1, y: -.2, scale: 1.5 } } };
  expect(captionTransform(placed, groups[0]).scale).toBe(1.5);
  for (const group of groups.slice(1)) expect(captionTransform(placed, group)).toEqual({ x: 0, y: 0, scale: 1 });
  const split = splitSegment(placed, 0, .25);
  expect(captionKey(split, captionGroups(mappedWords(split), 1)[0])).toBe(key);
  const resized = setCaptionVisualSize(placed, 132, key);
  expect(resized.captions).toEqual(doc.captions);
  expect(captionTransform(resized, groups[0]).size).toBe(132);
  expect(captionTransform(resized, groups[1]).size).toBeUndefined();
});

it("preserves a local placement when all words in the caption are replaced", () => {
  const key = captionKey(draft, draft.words);
  const placed = { ...draft, captionTransforms: { [key]: { x: .1, y: -.2, scale: 1.5 } } };
  const edited = replaceCaptionGroup(placed, draft.words.map(word => word.id), "A new phrase", 3);
  const [group] = captionGroups(mappedWords(edited), 4);
  expect(captionKey(edited, group)).not.toBe(key);
  expect(captionTransform(edited, group)).toEqual(placed.captionTransforms[key]);
});

it("edits a caption phrase in source time without changing surrounding words or highlights", () => {
  const before = structuredClone(draft);
  const edited = replaceCaptionGroup(draft, ["b"], "bright world", 3);
  expect(edited.words.map(word => word.text)).toEqual(["Hello", "bright", "world", "today"]);
  expect(edited.words[0]).toEqual(draft.words[0]);
  expect(edited.words[2]).toEqual(draft.words[1]);
  expect(edited.words[3]).toEqual(draft.words[2]);
  expect(edited.words[1].start).toBeGreaterThanOrEqual(0);
  expect(edited.words[1].end).toBeLessThanOrEqual(1);
  expect(draft).toEqual(before);
  expect(replaceCaptionGroup(draft, ["b"], "", 3).words.map(word => word.text)).toEqual(["Hello", "today"]);
});

it("edits a phrase across reordered source segments in its displayed order", () => {
  const edited = replaceCaptionGroup(draft, ["c", "a"], "Last first", 3);
  expect(edited.words.find(word => word.text === "Last")?.start).toBeGreaterThanOrEqual(2);
  expect(edited.words.find(word => word.text === "first")?.end).toBeLessThanOrEqual(0.5);
  expect(edited.words.find(word => word.id === "b")).toEqual(draft.words[1]);
});

it("renders continuous splits together while preserving cuts, repeats, and the draft", () => {
  const segments = [
    { id: "first", start: 0, end: 1.02 },
    { id: "split", start: 1.02, end: 3 },
    { id: "cut", start: 4, end: 5 },
    { id: "repeat", start: 4, end: 5 },
    { id: "tail", start: 5, end: 6 },
  ];
  const before = structuredClone(segments);
  expect(renderSegments(segments)).toEqual([
    { id: "first", start: 0, end: 3 },
    { id: "cut", start: 4, end: 5 },
    { id: "repeat", start: 4, end: 6 },
  ]);
  expect(segments).toEqual(before);
});

describe("non-destructive edits", () => {
  it("splits without changing duration or original state", () => {
    const next = splitSegment(draft, 0, 1.1);
    expect(next.segments).toHaveLength(2);
    expect(editDuration(next)).toBeCloseTo(3);
    expect(draft.segments).toHaveLength(1);
    expect(splitSegment(draft, 0, 0.01)).toBe(draft);
  });
  it("maps captions through reordered and duplicated cuts", () => {
    const doc = {
      ...draft,
      segments: [
        { id: "a", start: 1, end: 2 },
        { id: "b", start: 0, end: 1 },
      ],
    };
    const words = mappedWords(doc);
    expect(words.map((w) => [w.text, w.start, w.end])).toEqual([
      ["world", 0, 0.5],
      ["Hello", 1, 1.5],
    ]);
    expect(words[0].highlight).toBe(true);
    expect(captionGroups(words, 1)).toHaveLength(2);
  });
  it("does not repeat a word split across contiguous segments, including overlapping speech", () => {
    const doc = { ...draft, words: [
      { id: "a", start: 0, end: 1, text: "blue", highlight: true },
      { id: "b", start: 0.2, end: 0.8, text: "light", highlight: false },
    ], segments: [{ id: "one", start: 0, end: 0.5 }, { id: "two", start: 0.5, end: 1 }] };
    const original = JSON.stringify(doc);
    expect(mappedWords(doc)).toEqual(doc.words);
    expect(JSON.stringify(doc)).toBe(original);
    expect(mappedWords({ ...doc, segments: [{ id: "one", start: 0, end: 1 }, { id: "two", start: 0, end: 1 }] }).map(w => w.text)).toEqual(["blue", "light", "blue", "light"]);
  });
  it("retains downstream word timings after a phrase correction", () => {
    const next = replaceWords(draft.words, "Hello beautiful world today", 3);
    expect(next.find((w) => w.text === "world")).toEqual(draft.words[1]);
    expect(next.find((w) => w.text === "today")).toEqual(draft.words[2]);
    expect(next.every((w) => w.end > w.start && w.end <= 3)).toBe(true);
    expect(replaceWords(draft.words, "Hello earth today", 3)[1]).toMatchObject({
      text: "earth",
      start: 1,
      end: 1.5,
    });
  });
  it("edits Chinese captions word by word without spaces between them", () => {
    const words = ["今天", "很", "好。", "OK", "走", "吧"].map((text, i) => ({ id: `z${i}`, start: i, end: i + 0.8, text, highlight: i === 1 }));
    expect(replaceWords(words, "今天很好。OK 走吧", 6)).toEqual(words);
    expect(replaceWords(words, "今天 很 好。 OK 走 吧", 6)).toEqual(words);
    const next = replaceWords(words, "今天很冷。OK 走吧", 6);
    expect(next.map((w) => w.text)).toEqual(["今天", "很", "冷。", "OK", "走", "吧"]);
    expect(next.filter((w) => w.text !== "冷。")).toEqual(words.filter((w) => w.text !== "好。"));
    expect(next[2]).toMatchObject({ start: 2, end: 2.8 });
    const doc = { ...draft, words, segments: [{ id: "s", start: 0, end: 6 }] };
    expect(replaceCaptionGroup(doc, words.map((w) => w.id), "今天很好。OK 走吧", 6)).toBe(doc);
  });
  it("positions crop anchors and preserves original dimensions", () => {
    expect(
      frameRect({ ...draft.framing, x: 0 }, 1920, 1080, 1080, 1920).x,
    ).toBeCloseTo(0);
    const right = frameRect({ ...draft.framing, x: 1 }, 1920, 1080, 1080, 1920);
    expect(right.x + right.width).toBe(1080);
    expect(
      outputSize(
        { ...draft, framing: { ...draft.framing, aspect: "original" } },
        1280,
        720,
      ),
    ).toEqual({ width: 1280, height: 720 });
  });
  it("keeps the spoken word active until the next one starts", () => {
    const [group] = captionGroups(draft.words, 4);
    expect(activeWordIndex(group, 0)).toBe(0);
    expect(activeWordIndex(group, 0.9)).toBe(0);
    expect(activeWordIndex(group, 1)).toBe(1);
    expect(activeWordIndex(group, 2.4)).toBe(2);
  });
  it("finds active words, captions, and segment locations accurately across sorted and overlapping timings", () => {
    const manyWords = Array.from({ length: 120 }, (_, i) => ({
      id: `w${i}`,
      start: i * 0.5,
      end: i * 0.5 + 0.4,
      text: `word${i}`,
      highlight: false,
    }));
    const longDoc = {
      ...draft,
      segments: [
        { id: "s1", start: 0, end: 25 },
        { id: "s2", start: 30, end: 60 },
      ],
      words: manyWords,
    };
    expect(activeWordIdAt(longDoc, 0.1)).toBe("w0");
    expect(activeWordIdAt(longDoc, 0.45)).toBeNull();
    expect(activeWordIdAt(longDoc, 30.2)).toBe("w60");
    expect(captionAt(longDoc, 25.1)?.map((w) => w.id)).toContain("w60");
    expect(locate(longDoc, 25.2)).toEqual({ index: 1, source: 30.2 });
    expect(outputTime(longDoc, 1, 30.2)).toBeCloseTo(25.2, 5);

    const overlapping = {
      ...draft,
      words: [
        { id: "a", start: 0, end: 2.0, text: "long", highlight: false },
        { id: "b", start: 0.5, end: 1.0, text: "inner", highlight: false },
      ],
    };
    expect(activeWordIdAt(overlapping, 0.7)).toBe("a");
    expect(captionAt(overlapping, 0.7)?.[0].id).toBe("a");
  });
});

describe("framing a generated clip by hand", () => {
  // A landscape source whose generated 9:16 layout is kept beside it, as a clip opens in the studio.
  const asset = { hasLayout: true, width: 1920, height: 1080 };
  const generated = { ...draft, framing: { ...draft.framing, fit: "auto" as const } };

  it("knows when the clip still plays its generated layout", () => {
    expect(usesGeneratedLayout(generated, asset)).toBe(true);
    expect(usesGeneratedLayout(generated, { hasLayout: false })).toBe(false);
    expect(usesGeneratedLayout({ framing: { ...generated.framing, aspect: "square" } }, asset)).toBe(false);
    expect(usesGeneratedLayout(draft, asset)).toBe(false);
  });

  it("finds no room to move the generated layout until it is zoomed", () => {
    // The layout is already the size of the frame: x and y change nothing, so the studio must not offer them.
    expect(framingRoom(generated, asset)).toEqual({ x: false, y: false });
    expect(framingRoom({ framing: { ...generated.framing, zoom: 1.2 } }, asset)).toEqual({ x: true, y: true });
  });

  it("gives the whole source back, with room to drag sideways, when the framing is taken over", () => {
    const manual = { framing: manualFraming({ ...generated.framing, zoom: 1.4, x: 0.1, y: 0.9 }) };
    expect(manual.framing).toEqual({ aspect: "vertical", fit: "cover", zoom: 1, x: 0.5, y: 0.5 });
    expect(usesGeneratedLayout(manual, asset)).toBe(false);
    // A landscape video filling a vertical frame overflows left and right only.
    expect(framingRoom(manual, asset)).toEqual({ x: true, y: false });
    // Fitted whole, it has bars above and below and nothing to move until zoomed.
    expect(framingRoom({ framing: { ...manual.framing, fit: "contain" } }, asset)).toEqual({ x: false, y: true });
    expect(framingRoom({ framing: { ...manual.framing, fit: "contain", zoom: 1.5 } }, asset)).toEqual({ x: true, y: true });
  });
});

describe("cut boundaries and the clip's own footage", () => {
  it("names the end of the footage a requested cut lies beyond", () => {
    expect(beyondFootage(-2, 30)).toBe("start");
    expect(beyondFootage(33, 30)).toBe("end");
    // Inside, at the ends, and within rounding of them: nothing to report.
    for (const value of [0, 12.5, 30, 30.004, -0.004]) expect(beyondFootage(value, 30)).toBeNull();
    expect(beyondFootage(Number.NaN, 30)).toBeNull();
    // A drag reports only a clear pull past the end.
    expect(beyondFootage(30.15, 30, 0.2)).toBeNull();
    expect(beyondFootage(30.25, 30, 0.2)).toBe("end");
  });

  it("keeps a cut inside the footage however far it is asked to go", () => {
    const doc = { ...draft, segments: [{ id: "s", start: 4, end: 20 }] };
    expect(trimSegment(doc, "s", "end", 33, 30).segments[0]).toEqual({ id: "s", start: 4, end: 30 });
    expect(trimSegment(doc, "s", "start", -2, 30).segments[0]).toEqual({ id: "s", start: 0, end: 20 });
  });
});

it("clears the preview through a pause while preserving the editable caption and its placement", () => {
  const doc = {
    ...draft,
    segments: [{ id: "s", start: 0, end: 12 }],
    words: draft.words.map((w, i) => i ? { ...w, start: w.start + 8, end: w.end + 8 } : w),
  };
  const first = captionAt(doc, 0.1)!;
  const last = captionAt(doc, 9)!;
  expect(captionAt(doc, 0.5)).toBeUndefined();
  expect(captionAt(doc, 8.99)).toBeUndefined();
  expect(captionKey(doc, first)).toBe(captionKey(doc, last));
  expect(captionPhraseAt(first, 0.1)).toEqual(doc.words.slice(0, 1));
  expect(captionPhraseAt(last, 9)).toEqual(doc.words.slice(1));
  expect(captionPhraseAt(draft.words, 1.1)).toBe(draft.words);
});
