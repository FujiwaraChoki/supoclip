import { expect, it } from "vitest";
import { draft } from "./document.test-fixture";
import { mappedWords } from "./document";
import { addedWord, replaceScript, retimeWord, transcriptWords } from "./script";

const reordered = {
  ...draft,
  segments: [{ id: "last", start: 2, end: 3 }, { id: "first", start: 0, end: 0.9 }],
};

it("corrects the visible words in playback order and retains the hidden caption and highlights", () => {
  expect(transcriptWords(reordered).map(w => w.text)).toEqual(["today", "Hello"]);
  const words = replaceScript(reordered, "Later earlier");
  expect(words.map(w => w.text)).toEqual(["earlier", "world", "Later"]);
  expect(words[1]).toEqual(draft.words[1]);
  expect(words[2]).toEqual({ ...draft.words[2], text: "Later" });
});

it("keeps each new subtitle on visible footage when a script crosses a jump cut", () => {
  const words = replaceScript(reordered, "These are four words");
  expect(mappedWords({ ...reordered, words }).map(w => w.text)).toEqual(["These", "are", "four", "words"]);
  expect(words.filter(word => word.end > 0.9 && word.start < 2)).toEqual([draft.words[1]]);
});

it("keeps blank rows editable and corrects repeated footage once", () => {
  const doc = {
    ...reordered,
    words: draft.words.map(w => w.id === "a" ? { ...w, text: "" } : w),
    segments: [...reordered.segments, { id: "again", start: 2, end: 3 }],
  };
  expect(transcriptWords(doc).map(w => w.text)).toEqual(["today", ""]);
  const words = replaceScript(doc, "now soon");
  expect(mappedWords({ ...doc, words }).map(w => w.text)).toEqual(["now", "soon", "now"]);
});

it("ignores sub-microsecond remnants after a word cut", () => {
  const doc = { ...draft, segments: [{ id: "a", start: 0.4999999999999, end: 3 }] };
  expect(mappedWords(doc).map(w => w.text)).toEqual(["world", "today"]);
});

it("times visible words from playback zero, keeping retimed words inside their cut", () => {
  expect(transcriptWords(reordered).map(w => w.start)).toEqual([0, 1]);
  const doc = retimeWord(reordered, "c", "start", .25);
  expect(doc.words[2].start).toBe(2.25);
  expect(retimeWord(doc, "c", "end", 1.5).words[2].end).toBe(3);
  expect(retimeWord(doc, "a", "start", 0).words[0].start).toBe(0);
  expect(addedWord(doc, .75)).toEqual({ start: 2.75, end: 3 });
  expect(addedWord(doc, 1)).toEqual({ start: 0, end: .5 });
});

it("can retime through an uncut contiguous split and add a word at the end", () => {
  const doc = { ...draft, segments: [{ id: "one", start: 1, end: 1.2 }, { id: "two", start: 1.2, end: 3 }] };
  expect(retimeWord(doc, "b", "end", .7).words[1].end).toBe(1.7);
  expect(addedWord(doc, 2)).toEqual({ start: 2.9, end: 3 });
});
