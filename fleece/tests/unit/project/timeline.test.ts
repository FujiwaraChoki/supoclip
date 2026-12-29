import assert from "node:assert/strict";
import { test } from "node:test";
import { nearest, prepareNearest } from "../../../src/nearest.ts";
import { createTimeline } from "../../../src/project/index.ts";
import type { Project } from "../../../src/types.ts";
import { near, probe, probes, project, speak } from "./fixture.ts";

const two = (clips: Project["clips"]): Project => project({
  sources: {
    main: { path: "/footage/talk.mp4", words: speak("zero one two three four five six seven eight nine") },
    guest: { path: "/footage/guest.mp4", words: speak("hello half a million, thanks") },
  },
  clips,
});
const files = { ...probes, "/footage/guest.mp4": probe(20) };
const at = (p: Project, expr: string | number, after?: number) => createTimeline(p, files).time(expr, "x", after === undefined ? {} : { after });

test("clips sit back to back on frames, whatever their length", () => {
  const t = createTimeline(two(Array.from({ length: 40 }, (_, i) => ({ from: i * 0.1, to: i * 0.1 + 0.777 }))), files);
  assert.equal(t.clips.length, 40);
  t.clips.forEach((c, i) => {
    assert.equal(c.start, i === 0 ? 0 : t.clips[i - 1]!.end);
    near((c.end - c.start) * 30, Math.round((c.end - c.start) * 30), 1e-6);
    near((c.to - c.from) / c.speed, c.end - c.start, 1e-9);
  });
  assert.equal(t.duration, t.frames / 30);
});

test("words follow cuts, order, speed and source", () => {
  const p = two([{ from: "@w6", to: "@w8.end" }, { source: "guest", from: 0, to: 2.5 }, { from: 0, to: 2, speed: 2 }]);
  const t = createTimeline(p, files);
  assert.deepEqual(t.words.map((w) => w.ref), ["@w6", "@w7", "@w8", "@guest:w0", "@guest:w1", "@guest:w2", "@guest:w3", "@guest:w4", "@w0", "@w1", "@w2", "@w3"]);
  near(t.time("@w7", "x").seconds, 0.5);
  near(t.time("@guest:w1", "x").seconds, 1.4 + 0.5);
  near(t.time("@w2", "x").seconds, 1.4 + 2.5 + 0.5);
  near(t.time("@w2.end", "x").seconds, 1.4 + 2.5 + 0.7);
  assert.deepEqual(t.cuts, [t.clips[1]!.start, t.clips[2]!.start]);
  near(t.toSource(4.4)!.seconds, 1);
  near(t.toOutput("main", 1)[0], 4.4);
});

test("a source range used twice gives the word twice", () => {
  const p = two([{ from: 0, to: 2 }, { from: 0, to: 2 }]);
  near(at(p, "@w1").seconds, 0.5);
  near(at(p, "@w1", 1).seconds, 2.5);
  near(at(p, "@w1#2").seconds, 2.5);
  near(at(p, "@'one'#2").seconds, 2.5);
  assert.match(at(p, "@'one'#3").problem!.message, /2 times/);
  assert.equal(createTimeline(p, files).find("@w1", "x").words.length, 2);
});

test("a word cut in half belongs to one side and never reaches over the edge", () => {
  const t = createTimeline(two([{ from: 0, to: 0.6 }, { from: 0.6, to: 3 }]), files);
  assert.deepEqual(t.words.map((w) => w.ref), ["@w0", "@w1", "@w2", "@w3", "@w4", "@w5"]);
  assert.equal(t.words[1]!.start, t.clips[1]!.start);
  assert.deepEqual(t.cuts, [], "footage that simply continues is not a cut");
});

test("every way to write a time", () => {
  const p = two([{ from: 0, to: 5 }, { source: "guest", from: 0, to: 3 }]);
  for (const [expr, expected] of [
    [1.5, 1.5], ["1.5s", 1.5], ["1.5", 1.5], ["250ms", 0.25], ["@start", 0], ["@end", 8], ["@END -0.5s", 7.5], ["@start +1s", 1],
    ["@w2", 1], [" @w2 + 0.3s ", 1.3], ["@w2+300ms", 1.3], ["@w2.end-0.1s", 1.3], ["@guest:w0", 5], ["@guest:w0.end +0.1", 5.5],
    ["@'Half A Million'", 5.5], ["@“half-a-million”", 5.5], ["@'half a million!'.end", 6.9], ['@"million"', 6.5], ["@guest:'million' -0.5s", 6], ["@'TWO.'", 1],
  ] as const) near(at(p, expr).seconds, expected, 1e-6);
});

test("apostrophes, numbers and scripts without spaces can be quoted", () => {
  const words = speak("don't pay $1,000,000 or 1.5 今天 天气 很好 İstanbul");
  const p = project({ sources: { main: { path: "/footage/talk.mp4", words } } });
  const find = (expr: string) => createTimeline(p, files).find(expr, "x").words.map((w) => w.text).join(" ");
  assert.equal(find("@'don't'"), "don't");
  assert.equal(find("@'don’t pay'"), "don't pay");
  assert.equal(find("@'1000000'"), "$1,000,000");
  assert.equal(find("@'1.5'"), "1.5");
  assert.equal(find("@'今天天气'"), "今天 天气");
  assert.equal(find("@'15'"), "");
});

test("a word that was cut out is named, with its neighbours", () => {
  const { problem } = at(two([{ from: 0, to: 1.4 }, { from: 3, to: 5 }]), "@w4");
  assert.equal(problem!.code, "word-cut-out");
  assert.match(problem!.message, /w4 \(“four”\).*cut out/);
  assert.match(problem!.fix, /"@w2" \(“two”\) or "@w6" \(“six”\)/);
  assert.equal(at(two([{ from: 0, to: 1.4 }]), "@'four'").problem!.code, "word-cut-out");
  assert.match(at(two([{ from: 0, to: 1.4 }]), "@guest:w1").problem!.fix, /Add a clip/);
});

test("mistakes in times get one concrete fix", () => {
  const p = two([{ from: 0, to: 5 }]);
  assert.match(at(p, "@w99").problem!.message, /w0 to w9/);
  assert.match(at(p, "@'sevn'").problem!.fix, /@'seven'/);
  assert.match(at(p, "@seven").problem!.fix, /@'seven'/);
  assert.match(at(p, "@12").problem!.fix, /@w12/);
  assert.match(at(p, "@gest:w1").problem!.fix, /guest/);
  assert.equal(at(p, "1:30").problem!.code, "bad-time");
  assert.equal(at(p, NaN).problem!.code, "bad-time");
  assert.equal(at(p, 90).problem!.code, "time-out-of-range");
  assert.equal(at(p, "@w0 -0.2s").seconds, 0, "a little before the start is the start");
});

test("clips that cannot be shown are reported", () => {
  const codes = (clips: Project["clips"]) => createTimeline(two(clips), files).problems.map((p) => `${p.severity} ${p.code} ${p.where}`);
  assert.deepEqual(codes([{ source: "gest", from: 0, to: 1 }]), ["error unknown-source clips.0.source"]);
  assert.deepEqual(codes([{ from: 3, to: 2 }]), ["error clip-empty clips.0"]);
  assert.deepEqual(codes([{ from: 90, to: 95 }]), ["error clip-outside-source clips.0.from"]);
  assert.deepEqual(codes([{ from: 50, to: 95 }]), ["warning clip-outside-source clips.0.to"]);
  assert.deepEqual(codes([{ from: "@guest:w1", to: 2 }]), ["error wrong-source clips.0.from"]);
  assert.equal(createTimeline(two([{ from: 50, to: "@end" }]), files).duration, 10);
});

test("indexed phrase lookup preserves punctuation spans, partial cut-outs, multi-source, and guess limits", () => {
  const words = speak("Hello, — ... world! 1..5 1.2.3 1.٢ ﬁle ２００ ΟΣ ΣΟ alpha beta gamma", 0, 0.5);
  const p = project({
    sources: {
      main: { path: "/footage/talk.mp4", words },
      guest: { path: "/footage/guest.mp4", words: speak("guest hello world gamma delta", 0, 0.5) },
    },
    clips: [{ from: 0, to: 6.0 }, { source: "guest", from: 0, to: 1.5 }],
  });
  const t = createTimeline(p, files);

  // Empty-plain tokens inside a phrase stay part of the matched span; leading/trailing ones do not.
  assert.deepEqual(t.find("@'hello world'", "x").words.map((w) => w.text), ["Hello,", "—", "...", "world!"]);
  assert.deepEqual(t.find("@guest:'hello world'", "x").words.map((w) => w.text), ["hello", "world"]);
  assert.deepEqual(t.find("@'15'", "x").words.map((w) => w.text), ["1..5"]);
  assert.deepEqual(t.find("@'1.2.3'", "x").words.map((w) => w.text), ["1.2.3"]);
  assert.deepEqual(t.find("@'1.٢'", "x").words.map((w) => w.text), ["1.٢"]);
  assert.deepEqual(t.find("@'file 200'", "x").words.map((w) => w.text), ["ﬁle", "２００"]);
  assert.deepEqual(t.find("@'ος σο'", "x").words.map((w) => w.text), ["ΟΣ", "ΣΟ"]);

  // Partial cut-out: "beta" is in the clip (index 12) while "gamma" (index 13) was cut out.
  const partial = t.time("@'beta gamma'", "x").problem!;
  assert.equal(partial.code, "word-cut-out");
  assert.match(partial.fix, /"@w11" \(“alpha”\)/);

  // Source-qualified cut-out phrase uses that source's remaining neighbours.
  const guestCut = t.time("@guest:'gamma delta'", "x").problem!;
  assert.equal(guestCut.code, "word-cut-out");
  assert.match(guestCut.fix, /"@guest:w2" \(“world”\)/);

  // Near-match suggestions respect MAX_GUESSES (first 20 misses get suggestions, later misses get the generic fix).
  for (let i = 0; i < 20; i++) {
    const miss = t.find("@'helo wrld'", `m.${i}`).problem!;
    assert.match(miss.fix, /@'hello world'/i);
  }
  const afterCap = t.find("@'helo wrld'", "m.20").problem!;
  assert.match(afterCap.fix, /Use words exactly as they are in the transcript/);
});

test("nearest and prepareNearest match exact restricted Damerau-Levenshtein distance and tie-breaking", () => {
  const refDistance = (a: string, b: string): number => {
    let before: number[] = [], row = Array.from({ length: b.length + 1 }, (_, j) => j);
    for (let i = 1; i <= a.length; i++) {
      const next = [i];
      for (let j = 1; j <= b.length; j++) {
        const swapped = i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1] ? before[j - 2]! + 1 : Infinity;
        next.push(Math.min(row[j]! + 1, next[j - 1]! + 1, row[j - 1]! + (a[i - 1] === b[j - 1] ? 0 : 1), swapped));
      }
      [before, row] = [row, next];
    }
    return row[b.length]!;
  };
  const refNearest = (name: string, names: string[]): string | undefined => {
    if (name.length > 60) return undefined;
    const wanted = name.toLowerCase();
    let best: string | undefined, bestDistance = Infinity;
    for (const candidate of names) {
      const other = candidate.toLowerCase();
      const shortened = wanted.length > 2 && other.length > 2 && (other.startsWith(wanted) || wanted.startsWith(other));
      const far = shortened ? 1 : refDistance(wanted, other);
      if (far < bestDistance && far <= Math.max(1, Math.max(wanted.length, other.length) * 0.4)) [best, bestDistance] = [candidate, far];
    }
    return best;
  };

  const candidates = [
    "", "a", "ab", "ba", "abc", "acb", "abx", "abcd", "seven", "million dollars",
    "half a million", "İstanbul", "i\u0307stanbul", "今天 天气", "word100 word101 word102",
  ];
  const matcher = prepareNearest(candidates);
  const queries = [
    "", "a", "b", "ab", "ba", "abc", "acb", "abxy", "sevn", "sevne", "milion dolars",
    "half a milion", "istanbul", "İ", "İstanbul", "今天天气", "word100 wrd101 word102",
    "completely different phrase", "x".repeat(61),
  ];
  for (const q of queries) {
    const expected = refNearest(q, candidates);
    assert.equal(nearest(q, candidates), expected, `nearest(${JSON.stringify(q)})`);
    assert.equal(matcher(q), expected, `prepareNearest(${JSON.stringify(q)})`);
  }

  // Tie-breaking preserves first-seen candidate order, including prefix vs 1-edit ties.
  assert.equal(nearest("abc", ["abx", "abcd"]), "abx");
  assert.equal(nearest("abc", ["abcd", "abx"]), "abcd");
  assert.equal(prepareNearest(["abx", "abcd"])("abc"), "abx");
  assert.equal(prepareNearest(["abcd", "abx"])("abc"), "abcd");
});
