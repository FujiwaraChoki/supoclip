import { describe, expect, it } from "vitest";
import { joinWords, lineWidth, needsSpace, splitWords, wordGaps, wordLefts, writtenText } from "./spacing";

// The same cases are in backend/tests/unit/test_word_spacing.py.
const WRITTEN: [string[], string][] = [
  [["今", "天", "天", "气", "很", "好"], "今天天气很好"],
  [["我", "用", "iPhone", "拍", "了", "20", "张"], "我用 iPhone 拍了 20 张"],
  [["你好，", "OK？", "Let's", "go"], "你好，OK？Let's go"],
  [["he", "said", "「", "はい", "」", "twice"], "he said「はい」twice"],
  [["“你", "好”", "他", "说", "—", "对"], "“你好”他说—对"],
  [["人々", "が", "集まる"], "人々が集まる"],
  [["น้ำ", "กิน", "ดี"], "น้ำกินดี"],
  [["안녕하세요", "여러분"], "안녕하세요 여러분"],
  [["Where's", "the", "money?"], "Where's the money?"],
  [["wait", "—", "no"], "wait — no"],
  [["नमस्ते", "दोस्तों"], "नमस्ते दोस्तों"],
];

describe("spaces between words", () => {
  it.each(WRITTEN)("joins %j", (words, text) => {
    expect(joinWords(words)).toBe(text);
    expect(writtenText(words.join(" "))).toBe(text);
    expect(writtenText(text)).toBe(text);
  });

  it.each(WRITTEN)("cuts the line back into %j", (words, text) => {
    expect(splitWords(text, words)).toEqual(words);
  });

  it("leaves other text and gaps as they are", () => {
    expect(writtenText("two  spaces ")).toBe("two  spaces ");
    expect(splitWords("  plain words, kept ", ["plain"])).toEqual(["plain", "words,", "kept"]);
    expect(wordGaps(["a", "b", "c"], 9)).toEqual([9, 9, 9]);
    expect(wordGaps(["今", "天", "ok"], 9, 1)).toEqual([1, 9, 9]);
    expect(needsSpace("a", "b")).toBe(true);
  });

  it("splits new text by character and keeps other scripts' words whole", () => {
    expect(splitWords("今天用iPhone拍，好！")).toEqual(["今", "天", "用", "iPhone", "拍，", "好！"]);
    expect(splitWords("说“你好”吧「OK」")).toEqual(["说", "“你", "好”", "吧", "「OK」"]);
    expect(splitWords("用iPhone拍", ["用", "i", "拍"])).toEqual(["用", "iPhone", "拍"]);
  });

  it("keeps the spoken words around an edit", () => {
    expect(splitWords("今天很冷。", ["今天", "很", "热。"])).toEqual(["今天", "很", "冷。"]);
    expect(splitWords("我们我好", ["我", "们", "我们", "好"])).toEqual(["我", "们", "我", "好"]);
  });
});

describe("word positions on a line", () => {
  const ARABIC = "\u0645\u0631\u062d\u0628\u0627", ARABIC_2 = "\u0628\u0643\u0645";
  /** Words from left to right, with the empty space before each (words are 10 wide per character, a space is 6). */
  const line = (words: string[], tight = 0) => {
    const widths = words.map((w) => Array.from(w).length * 10), gaps = wordGaps(words, 6, tight);
    const lefts = wordLefts(words, widths, gaps, 100);
    const total = lineWidth(words.map((_, i) => i), widths, gaps);
    expect(Math.min(...lefts)).toBe(100);
    expect(Math.max(...lefts.map((x, i) => x + widths[i]))).toBe(100 + total);
    const order = words.map((_, i) => i).sort((a, b) => lefts[a] - lefts[b]);
    return order.map((i, k) => [words[i], k ? lefts[i] - lefts[order[k - 1]] - widths[order[k - 1]] : 0]);
  };

  it("keeps the space between words of spaced scripts, in both directions", () => {
    expect(line(["one", "two", "three"])).toEqual([["one", 0], ["two", 6], ["three", 6]]);
    expect(line(["\u0939\u093f\u0928\u094d\u0926\u0940", "\u092e\u0947\u0902"]).map(([, gap]) => gap)).toEqual([0, 6]);
    expect(line([ARABIC, ARABIC_2])).toEqual([[ARABIC_2, 0], [ARABIC, 6]]);
  });

  it("puts none between Chinese, Japanese and Thai words", () => {
    expect(line(["今", "天", "用", "iPhone"])).toEqual([["今", 0], ["天", 0], ["用", 0], ["iPhone", 6]]);
    expect(line(["วันนี้", "ดี"]).map(([, gap]) => gap)).toEqual([0, 0]);
  });

  it("keeps Japanese together and in order inside an Arabic line", () => {
    expect(line([ARABIC, "日", "本", "語", ARABIC_2]))
      .toEqual([[ARABIC_2, 0], ["日", 6], ["本", 0], ["語", 0], [ARABIC, 6]]);
  });

  it("a template's letter spacing goes between Chinese words, not between Thai ones", () => {
    expect(line(["今", "天"], 2)).toEqual([["今", 0], ["天", 2]]);
    expect(line(["วันนี้", "ดี"], 2).map(([, gap]) => gap)).toEqual([0, 0]);
  });
});
