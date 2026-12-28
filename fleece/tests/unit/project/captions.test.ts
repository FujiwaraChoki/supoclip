import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { captionWords, groupWords, usualGroup, withoutTold } from "../../../src/project/captions.ts";
import type { OutputWord, Word } from "../../../src/types.ts";
import { library, near, speak } from "./fixture.ts";

const group = (words: Word[], extra: { maxWords?: number; maxChars?: number; cuts?: number[]; shots?: number[] } = {}) => {
  const { maxWords = 3, maxChars = 16, cuts = [], shots = [] } = extra;
  const spoken: OutputWord[] = words.map((w, i) => ({ ref: `@w${i}`, ...w }));
  return groupWords(captionWords(spoken, { key: new Set(), replace: new Map(), maxChars }), { maxWords, maxChars, fps: 30, cuts, shots }, 100);
};
const lines = (...args: Parameters<typeof group>) => group(...args).map((g) => g.words.map((w) => w.shown).join(" "));

test("groups respect words, characters and phrases, and leave no single word over", () => {
  assert.deepEqual(lines(speak("one two three four")), ["one two", "three four"]);
  assert.deepEqual(lines(speak("we did it. Then we left, quickly")), ["we did it", "Then we left", "quickly"]);
  assert.deepEqual(lines(speak("extraordinary circumstances are here")), ["extraordinary", "circumstances", "are here"]);
  assert.deepEqual(lines(speak("Wait... really?! Yes! No.")), ["Wait...", "really?!", "Yes!", "No"]);
  assert.deepEqual(lines(speak("a donaudampfschifffahrtsgesellschaft b")), ["a", "donaudampfschifffahrtsgesellschaft", "b"], "a word longer than a line stands alone");
});

test("amounts, names and abbreviations stay whole", () => {
  assert.deepEqual(lines(speak("Mr. Smith paid $1,000,000, or 99.9% of it.")), ["Mr. Smith paid", "$1,000,000", "or 99.9%", "of it"]);
  assert.deepEqual(lines(speak("the U.S. at 3:30, e.g. here")).join(" "), "the U.S. at 3:30 e.g. here");
});

test("a pause, another speaker or a cut starts a new group", () => {
  assert.deepEqual(lines([...speak("one two"), ...speak("three", 1.6)]), ["one two", "three"]);
  assert.deepEqual(lines(speak("one two three").map((w, i) => ({ ...w, speaker: i < 1 ? "A" : "B" }))), ["one", "two three"]);
  assert.deepEqual(lines(speak("one two three"), { cuts: [1] }), ["one two", "three"]);
});

test("an article with a long silence after it waits for its word", () => {
  const groups = group([...speak("it is close. The"), ...speak("low rumble of thunder", 6)]);
  const first = groups.find((g) => g.words.some((w) => w.shown === "The"))!;
  assert.ok(first.words.length > 1 && first.start > 5.8, JSON.stringify(groups.map((g) => [g.start, g.words.map((w) => w.shown)])));
  assert.deepEqual(lines([...speak("The"), ...speak("end", 6)], { cuts: [3] }), ["The", "end"], "not across a cut");
});

test("no gap between groups in running speech, and none hangs on through silence", () => {
  const groups = group([...speak("one two three four five six"), ...speak("later", 9)]);
  for (const [i, g] of groups.slice(0, -2).entries()) assert.equal(g.end, groups[i + 1]!.start);
  near(groups.at(-2)!.end, 2.9 + 0.35, 0.04);
  for (const g of groups) for (const t of [g.start, g.end]) near(t * 30, Math.round(t * 30), 1e-6);
});

test("languages without spaces count characters, not words", () => {
  const cjk = lines(speak("今 天 天 气 很 好 我 们 去"));
  assert.deepEqual(cjk.map((l) => l.replaceAll(" ", "").length), [9]);      // a letter is as wide as one and a half capitals
  const sentence = group([{ text: "今天天气很好我们一起去公园散步吧。", start: 0, end: 4 }]);
  assert.ok(sentence.length >= 2);
  assert.equal(sentence.flatMap((g) => g.words.map((w) => w.shown)).join(""), "今天天气很好我们一起去公园散步吧");
  assert.ok(sentence.every((g, i) => i === 0 || g.start > sentence[i - 1]!.start));
  assert.deepEqual(lines(speak("مرحبا، كيف حالك؟")), ["مرحبا", "كيف حالك؟"]);
});

test("words at the same instant do not make empty groups", () => {
  const groups = group([{ text: "one.", start: 1, end: 1 }, { text: "two.", start: 1.001, end: 1.001 }, { text: "three", start: 1.5, end: 1.6 }]);
  assert.deepEqual(groups.map((g) => g.words.length), [2, 1]);
  assert.ok(groups.every((g) => g.end > g.start));
});

test("corrections are shown exactly, hidden words leave no trace", () => {
  const words: OutputWord[] = speak("mister bistro, um said.").map((w, i) => ({ ref: `@w${i}`, ...w }));
  const shown = captionWords(words, { key: new Set([words[3]!]), replace: new Map([[words[1]!, "Bistro Inc."], [words[2]!, ""]]), maxChars: 16 });
  assert.deepEqual(shown.map((w) => [w.shown, w.key]), [["mister", false], ["Bistro Inc.", false], ["said", true]]);
});

test("a word said in no time does not flash up alone", () => {
  assert.deepEqual(lines(speak("Wait, wait, wait! Stop it now", 0, 0.15)), ["Wait wait wait!", "Stop it now"]);
  assert.deepEqual(lines([{ text: "Anna.", start: 0, end: 0.05 }, ...speak("you should", 0.1)]), ["Anna you should"]);
  assert.deepEqual(lines([{ text: "Anna.", start: 0, end: 0.05, speaker: "A" }, ...speak("you should", 0.1).map((w) => ({ ...w, speaker: "B" }))]), ["Anna", "you should"]);
});

test("a caption template's example says how many words a group has", () => {
  const template = library().get("caption-pop@1")!;
  assert.deepEqual(usualGroup(template), { maxWords: 3, maxChars: 16 });
  assert.deepEqual(usualGroup({ ...template, example: { props: { words: [{ text: "静かな" }, { text: "夜" }] }, duration: 1 } }), { maxWords: 2, maxChars: 7 });
});

test("captions do not hang on into the next shot", () => {
  const [first] = group([...speak("one two"), ...speak("three", 2.2)], { cuts: [1.1] });
  near(first!.end, 1.1, 1e-9);
});

test("a shot change does not divide a phrase, but nothing hangs on or is joined over it", () => {
  const [spoken] = group(speak("one two three"), { shots: [0.7] });
  assert.equal(spoken!.words.length, 3);
  near(group([...speak("one two"), ...speak("three", 2.2)], { shots: [1.1] })[0]!.end, 1.1, 1e-9);
  const quick = [{ text: "Anna.", start: 0, end: 0.05 }, ...speak("you should", 0.1)];
  assert.deepEqual(lines(quick, { shots: [0.1] }), ["Anna", "you should"]);
});

test("a corrected spelling still ends the sentence it ended", () => {
  const words: OutputWord[] = speak("ask bistro. Then go").map((w, i) => ({ ref: `@w${i}`, ...w }));
  const shown = captionWords(words, { key: new Set(), replace: new Map([[words[1]!, "Bistro Inc"]]), maxChars: 16 });
  assert.deepEqual(groupWords(shown, { maxWords: 4, maxChars: 30, fps: 30, cuts: [] }, 9).map((g) => g.words.map((w) => w.shown).join(" ")), ["ask Bistro Inc", "Then go"]);
});

test("captions leave words to a scene that shows them, and only those", () => {
  const groups = group(speak("we built it. Nobody believed us. So we left"));
  const left = (text: string, start = 0, end = 4) => withoutTold(groups, [{ start, end, text }]).map((g) => g.words.map((w) => w.shown).join(" "));
  assert.deepEqual(left("Nobody believed us!", 1.4), ["we built it", "So we left"]);
  assert.equal(left("Built by nobody").length, groups.length, "one word in common is not a repetition");
  assert.equal(left("Nobody believed us", 9, 12).length, groups.length, "the words were said at another time");
});

describe("speech without spaces", () => {
  const said = (pieces: string[]) => pieces.map((text, i): OutputWord => ({ ref: `@w${i}`, text, start: i * 0.1, end: (i + 1) * 0.1 }));
  const shown = (pieces: string[]) => captionWords(said(pieces), { key: new Set(), replace: new Map(), maxChars: 12 });

  test("pieces of words are put together again, and a caption never ends inside one", () => {
    const words = shown(["ま", "さ", "に", "デ", "ィ", "ズ", "ニ", "ー", "ラ", "ンド", "の", "ア", "ト", "ラ", "ク", "ショ", "ン", "です"]);
    const texts = words.map((w) => w.text);
    assert.equal(texts.join(""), "まさにディズニーランドのアトラクションです");
    assert.ok(texts.some((t) => t.startsWith("ディズニー")) && texts.some((t) => t.startsWith("アトラクション")), texts.join("|"));
    assert.ok(!texts.some((t) => /^[ーィンの]/u.test(t)), texts.join("|"));
    words.forEach((w, i) => assert.ok(w.end > w.start && (i === 0 || w.start >= words[i - 1]!.end - 1e-6)));
    assert.ok(Math.abs(words.find((w) => w.text.startsWith("アトラク"))!.start - 1.1) < 1e-6);
  });

  test("a sentence, a pause and other scripts end the run", () => {
    assert.deepEqual(shown(["東", "京", "。", "Fleece", "は", "速", "い"]).map((w) => w.shown).slice(0, 2), ["東京", "Fleece"]);
  });
});

test("a number and what it counts stand together", () => {
  assert.deepEqual(lines(speak("it has a 4,056 mAh battery"), { maxWords: 3, maxChars: 14 }), ["it has", "a 4,056 mAh", "battery"]);
});

test("a word nobody can say for that long does not hang on", () => {
  const groups = group([{ text: "Go!", start: 0, end: 6 }, { text: "Stand", start: 6, end: 6.3 }, { text: "up", start: 6.3, end: 6.5 }]);
  near(groups[0]!.end, 1.6 + 0.35, 0.04);
  assert.equal(group([{ text: "Goooal!", start: 0, end: 1.5 }])[0]!.end, 1.8333333333333333);
});
