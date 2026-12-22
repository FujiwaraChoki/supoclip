import { expect, it } from "vitest";
import { correctWords } from "./corrections";
import { draft } from "./document.test-fixture";

function phrase(...words: string[]) {
  return { ...draft, words: words.map((text, i) => ({ ...draft.words[i], text })) };
}

it("matches literal, case-insensitive whole words and keeps punctuation, emphasis and timing", () => {
  const doc = phrase("“c++”", "C++.", "C++17");
  const result = correctWords(doc, [{ find: "C++", replace: "C#" }]);
  expect(result.count).toBe(2);
  expect(result.first).toBe(0);
  expect(result.words).toEqual(phrase("“C#”", "C#.", "C++17").words);
  expect(doc.words[0].text).toBe("“c++”");
});

it("gives multi-word corrections their source times and does not cascade", () => {
  const doc = phrase("«ÜBER", "Clip!»", "extra");
  const result = correctWords(doc, [
    { find: "über", replace: "short" }, { find: "über clip", replace: "ÜberClip" },
    { find: "ÜberClip", replace: "nested" }, { find: "extra", replace: "two words" },
  ]);
  expect(result.count).toBe(2);
  expect(result.words[0]).toEqual({ ...doc.words[0], text: "«ÜberClip!»", end: 1.5, highlight: true });
  expect(result.words[1]).toEqual({ ...doc.words[2], text: "two", end: 2.25 });
  expect(result.words[2]).toMatchObject({ text: "words", start: 2.25, end: 2.5 });
  expect(new Set(result.words.map(w => w.id)).size).toBe(3);
});

it("counts repeated footage once, and never joins through removed audio or changes hidden words", () => {
  const doc = { ...draft, segments: [
    { id: "one", start: 0, end: .5 }, { id: "two", start: 2, end: 3 }, { id: "three", start: 2, end: 3 },
  ] };
  const result = correctWords(doc, [
    { find: "hello today", replace: "bad" }, { find: "world", replace: "hidden" },
    { find: "today", replace: "now" },
  ]);
  expect(result.count).toBe(1);
  expect(result.first).toBe(.5);
  expect(result.words).toEqual(phrase("Hello", "world", "now").words);
  expect(correctWords(doc, [{ find: "today", replace: "today" }]).words).toBe(doc.words);
});

it("doesn’t shift words over a trim boundary or count sub-microsecond remnants", () => {
  const doc = { ...draft, segments: [{ id: "s", start: .4999999999999999, end: 1.25 }] };
  expect(correctWords(doc, [{ find: "hello", replace: "hi" }, { find: "world", replace: "my friend" }]).words).toBe(doc.words);
});
