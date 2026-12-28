import assert from "node:assert/strict";
import { test } from "node:test";
import { importWords } from "../../../src/analyze/words.ts";
import { FleeceError } from "../../../src/errors.ts";

const texts = (json: unknown) => importWords(json).map((w) => w.text);
const code = (json: unknown) => { try { importWords(json); return "none"; } catch (e) { return e instanceof FleeceError ? e.problems[0]?.code : String(e); } };

test("AssemblyAI: milliseconds become seconds and speakers stay", () => {
  assert.deepEqual(importWords({ id: "x", words: [
    { text: "Every", start: 120, end: 400, confidence: 0.9, speaker: "A" },
    { text: "kite", start: 400, end: 710, confidence: 0.9, speaker: "B" },
  ] }), [{ text: "Every", start: 0.12, end: 0.4, speaker: "A" }, { text: "kite", start: 0.4, end: 0.71, speaker: "B" }]);
});

test("Fleece's own list passes through unchanged", () => {
  const words = [{ text: "One", start: 0, end: 0.3 }, { text: "kite", start: 2400.5, end: 2401 }];
  assert.deepEqual(importWords(words), words);
});

test("Whisper: split numbers and compounds are joined, words are not", () => {
  const words = [" The", " kite", " cost", " $1", ",000", " for", " a", " 20", "-year", "-old", " pilot", "."].map((word, i) => ({ word, start: i * 0.2, end: i * 0.2 + 0.2, probability: 1 }));
  assert.deepEqual(texts({ text: "", segments: [{ id: 0, words }] }), ["The", "kite", "cost", "$1,000", "for", "a", "20-year-old", "pilot."]);
  const joined = importWords({ segments: [{ words }] })[3];
  assert.deepEqual([joined?.start, joined?.end], [0.6, 1]);
});

test("OpenAI's API strips the spaces, so only obvious pieces are joined", () => {
  const words = ["It", "costs", "$1", ",500", "or", "50", "%", "off"].map((word, i) => ({ word, start: i, end: i + 0.5 }));
  assert.deepEqual(texts({ task: "transcribe", words }), ["It", "costs", "$1,500", "or", "50%", "off"]);
});

test("faster-whisper as a bare list of segments; pieces never join across segments", () => {
  assert.deepEqual(texts([{ start: 0, end: 1, words: [{ word: " Fly", start: 0, end: 0.4 }, { word: " high", start: 0.4, end: 1 }] }, { words: [{ word: "Kites", start: 1, end: 1.4 }, { word: " fall", start: 1.4, end: 2 }] }]), ["Fly", "high", "Kites", "fall"]);
});

test("WhisperX: a word without times is placed between its neighbours", () => {
  const words = importWords({ segments: [{ words: [{ word: "In", start: 1, end: 1.2 }, { word: "2014" }, { word: "we", start: 1.8, end: 2 }] }] });
  assert.deepEqual(words[1], { text: "2014", start: 1.2, end: 1.8 });
});

test("whisper.cpp tokens and -ml 1", () => {
  const token = (text: string, from: number, to: number) => ({ text, offsets: { from, to } });
  const full = { transcription: [{ text: " A kite", offsets: { from: 0, to: 900 }, tokens: [token("[_BEG_]", 0, 0), token(" A", 0, 200), token(" ki", 200, 500), token("te", 500, 900), token(".", 900, 920), token("[_TT_45]", 900, 900)] }] };
  assert.deepEqual(importWords(full), [{ text: "A", start: 0, end: 0.2 }, { text: "kite.", start: 0.2, end: 0.92 }]);
  assert.deepEqual(texts({ transcription: [token("", 0, 0), token(" A", 0, 200), token(" kite", 200, 900)] }), ["A", "kite"]);
});

test("Deepgram: punctuated words, numeric speakers, two channels in time order", () => {
  const channel = (words: unknown[]) => ({ alternatives: [{ words }] });
  assert.deepEqual(importWords({ results: { channels: [channel([{ word: "hello", punctuated_word: "Hello,", start: 0.1, end: 0.5, speaker: 0 }])] } }), [{ text: "Hello,", start: 0.1, end: 0.5, speaker: "0" }]);
  assert.deepEqual(importWords({ results: { channels: [channel([{ word: "hi", start: 0, end: 0.4 }, { word: "good", start: 1, end: 1.3 }]), channel([{ word: "hey", start: 0.5, end: 0.8 }])] } }).map((w) => `${w.speaker}:${w.text}`), ["0:hi", "1:hey", "0:good"]);
});

test("YouTube json3: rolling events do not stretch words", () => {
  const words = importWords({ wireMagic: "pb3", events: [
    { tStartMs: 0, dDurationMs: 9000, id: 1 },
    { tStartMs: 1000, dDurationMs: 5000, segs: [{ utf8: "every" }, { utf8: " kite", tOffsetMs: 300 }, { utf8: " flies", tOffsetMs: 700 }] },
    { tStartMs: 3000, dDurationMs: 2000, aAppend: 1, segs: [{ utf8: "\n" }] },
    { tStartMs: 3010, dDurationMs: 5000, segs: [{ utf8: "until" }, { utf8: " $1", tOffsetMs: 200 }, { utf8: ",000", tOffsetMs: 400 }] },
  ] });
  assert.deepEqual(words.map((w) => w.text), ["every", "kite", "flies", "until", "$1,000"]);
  assert.deepEqual([words[0]?.start, words[0]?.end, words[1]?.end], [1, 1.3, 1.7]);
  assert.ok((words[2]?.end ?? 9) < 2.5, "the last word of an event ends soon after it starts");
});

test("one entry with two words does not glue the rest of the transcript together", () => {
  const words = importWords([{ text: "union?", start: 0, end: 0.4 }, { text: "Are you", start: 0.5, end: 0.9 }, { text: "sure", start: 1, end: 1.3 }, { text: "now", start: 1.3, end: 1.6 }]);
  assert.deepEqual(words.map((w) => w.text), ["union?", "Are", "you", "sure", "now"]);
});

test("languages without spaces are not glued into one word", () => {
  assert.deepEqual(texts({ segments: [{ words: [{ word: "风", start: 0, end: 0.2 }, { word: "筝", start: 0.2, end: 0.4 }, { word: " kite", start: 0.4, end: 0.8 }] }] }), ["风", "筝", "kite"]);
});

test("times come out ordered, without overlaps or empty words", () => {
  const words = importWords([
    { text: "a", start: 0.5, end: 0.9 }, { text: "b", start: 0.7, end: 0.7 }, { text: "c", start: 0.6, end: 1.2 }, { text: " ", start: 1.2, end: 1.3 }, { text: "d", start: -1, end: Number.NaN },
  ]);
  assert.equal(words.length, 4);
  words.forEach((w, i) => {
    assert.ok(w.end > w.start, `${w.text} has a length`);
    if (i > 0) assert.ok(w.start >= (words[i - 1]?.end ?? 0), `${w.text} starts after the word before it ends`);
  });
});

test("an empty transcript is fine, an unknown or phrase-level one is explained", () => {
  assert.deepEqual(importWords({ words: [] }), []);
  assert.deepEqual(importWords([]), []);
  assert.equal(code({ hello: 1 }), "words-format");
  assert.equal(code("text"), "words-format");
  assert.equal(code([1, 2]), "words-format");
  assert.equal(code({ segments: [{ text: "one long phrase with a single time", start: 0, end: 3 }] }), "no-word-times");
});
