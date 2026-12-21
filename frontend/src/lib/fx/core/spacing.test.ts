import { describe, expect, it } from "vitest";
import { joinWords, needsSpace, splitWords, wordGaps, writtenText } from "./spacing";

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
