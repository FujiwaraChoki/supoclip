import { availableCuts, clockText, parseClock, rangeIssue, transcriptFinder, sentenceEdge, type MomentSource } from "./source-moments";

const words = ["Café,", "now.", "Next", "time!", "你好", "世界。"].map((text, i) => ({ start: i, end: i + .8, text }));
const source: MomentSource = {
  available: [[0, 5], [5.01, 20]], duration: 30, words, transcript: "", min_seconds: 1, max_seconds: 10, active: null,
};

it("matches phrases across words in the source language", () => {
  const search = transcriptFinder(words);
  expect(search("cafe now")).toEqual([[0, 1]]);
  expect(search("你好世界")).toEqual([[4, 5]]);
  expect(search(". ")).toEqual([]);
});

it("highlights exact slices of an untimed transcript across accents, emoji and line breaks", () => {
  const transcript = "🌅 Café,\nnow and cafe\u0301 now. 你好世界。";
  const search = transcriptFinder([], transcript);
  expect(search("cafe now").map(([a, b]) => transcript.slice(a, b))).toEqual(["Café,\nnow", "cafe\u0301 now"]);
  expect(transcript.slice(...search("你好")[0])).toBe("你好");
});

it("keeps the exact clock across paragraphs, seconds and long recordings", () => {
  expect(parseClock("1:04:12,35")).toBe(3852.35);
  expect(parseClock("64:12.350")).toBe(3852.35);
  expect(parseClock("3852.35")).toBe(3852.35);
  expect(clockText(59.9997)).toBe("1:00");
  for (const time of [1, .667, 65.5, 3730.003]) expect(parseClock(clockText(time))).toBe(time);
  for (const value of ["-1", "1:60", "2:61:10", "", "1:2:3:4"]) expect(parseClock(value)).toBeNaN();
});

it("never bridges a hole in saved footage", () => {
  expect(rangeIssue(source, 0, 5)).toBeNull();
  expect(rangeIssue(source, 1, 5.01)).toBe("unavailable");
  expect(rangeIssue(source, 0, 20)).toBe("length");
  expect(rangeIssue(source, NaN, 10)).toBe("invalid");
});

it("suggests usable portions of the selection, preserving exact edges and never crossing a gap", () => {
  expect(availableCuts(source, 3.425, 7.18)).toEqual([[3.425, 5], [5.01, 7.18]]);
  expect(availableCuts(source, 4.001, 6.01)).toEqual([[5.01, 6.01]]);
  expect(availableCuts(source, 19.5, 22)).toEqual([]);
  const copies: MomentSource = { ...source, available: [[0, 6], [4, 10]] };
  expect(availableCuts(copies, 1.5, 8.23)).toEqual([[1.5, 6], [4, 8.23]]);
});

it("finds adjacent sentences without extending past the transcript", () => {
  expect(sentenceEdge(words, "start", 2)).toBe(0);
  expect(sentenceEdge(words, "end", 1.8)).toBe(3.8);
  expect(sentenceEdge(words, "start", 5.1)).toBe(4);
  expect(sentenceEdge(words, "start", 0)).toBeNull();
  expect(sentenceEdge(words, "end", 5.8)).toBeNull();
});
