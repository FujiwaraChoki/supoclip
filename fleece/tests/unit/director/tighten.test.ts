import assert from "node:assert/strict";
import { test } from "node:test";
import { piecesOf, tighten, type SpokenWord } from "../../../src/director/tighten.ts";
import type { ModelRequest } from "../../../src/types.ts";

/** Half a second for each word. */
const say = (text: string, speaker?: string): SpokenWord[] => text.split(" ").map((word, i) => ({ text: word, start: i / 2, end: i / 2 + 0.4, ...(speaker ? { speaker } : {}) }));
const WORDS = say("So um yeah hello there everybody. Kites crash because the tail is short. I mean, they crash a lot. A short tail makes a kite spin. You know, like I said. So make the tail five times as long as the kite. It never crashed again. Thanks for watching this and see you soon.");
const answer = (cuts: object[]) => async () => ({ json: { cuts }, usage: { inputTokens: 5, outputTokens: 1, costUsd: 0.001 } });
const left = (cuts: { from: number; to: number }[]): string => WORDS.filter((_, i) => !cuts.some((c) => i >= c.from && i <= c.to)).map((w) => w.text).join(" ");

test("pieces are clauses, and end at pauses and speakers", () => {
  const read = (words: SpokenWord[]): string[] => piecesOf(words).map(({ from, to }) => words.slice(from, to + 1).map((w) => w.text).join(" "));
  assert.deepEqual(read(say("Well, it works. Right?")), ["Well,", "it works.", "Right?"]);
  const [a, b, c] = say("one two three");
  assert.deepEqual(read([a!, { ...b!, start: 2, end: 2.4 }, { ...c!, start: 2.5, end: 3 }]), ["one", "two three"]);
  assert.deepEqual(read([{ ...a!, speaker: "A" }, { ...b!, speaker: "B" }]), ["one", "two"]);
  assert.ok(piecesOf(say(Array(40).fill("word").join(" "))).length > 2, "speech without punctuation is divided, too");
});

test("the model sees numbered pieces, and its cuts come back as words", async () => {
  let asked: ModelRequest | undefined;
  const { cuts, removed, usage } = await tighten({ words: WORDS, title: "Why kites crash" }, async (request) => {
    asked = request;
    return answer([{ from: 1, to: 1, why: "hello", sure: 10 }, { from: 10, to: 10, why: "over", sure: 9 }])();
  });
  assert.match(asked!.text, /Why kites crash[\s\S]*\n1: So um yeah hello there everybody\.\n2: Kites crash/);
  assert.ok(left(cuts).startsWith("Kites crash because") && left(cuts).endsWith("never crashed again."));
  assert.ok(removed > 5 && usage.costUsd === 0.001);
});

test("never too much goes, and the surest cuts come first", async () => {
  const { cuts } = await tighten({ words: WORDS }, answer([{ from: 2, to: 9, why: "taste", sure: 8 }, { from: 10, to: 10, why: "over", sure: 10 }]));
  assert.ok(left(cuts).startsWith("So um yeah") && left(cuts).endsWith("never crashed again."), "the large cut would leave too little");
});

test("doubtful, impossible and repeated cuts change nothing", async () => {
  const { cuts } = await tighten({ words: WORDS }, answer([{ from: 1, to: 1, why: "", sure: 5 }, { from: 0, to: 1, why: "", sure: 9 }, { from: 9, to: 99, why: "", sure: 9 }, { from: 3, to: 2, why: "", sure: 9 }]));
  assert.deepEqual(cuts, []);
  const twice = await tighten({ words: WORDS }, answer([{ from: 1, to: 1, why: "", sure: 9 }, { from: 1, to: 1, why: "", sure: 9 }]));
  assert.equal(twice.cuts.length, 1);
  await assert.rejects(tighten({ words: WORDS }, async () => ({ json: "?" })), /no list of cuts/);
});

test("a short clip is not worth a question", async () => {
  assert.deepEqual((await tighten({ words: WORDS.slice(0, 12) }, async () => { throw new Error("not asked"); })).cuts, []);
});
