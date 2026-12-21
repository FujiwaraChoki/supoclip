// @vitest-environment node
import { describe, expect, it } from "vitest";
import { accent, opsAt, prep, templateScene, texts } from "./captions/wp8.testkit";
import { stripEdgePunct } from "./captions/looks";
import { hookBlock } from "./hook";
import { FONT_FALLBACK } from "./layout";
import { stickerOps } from "./looks/sticker";
import { directedText, joinsLetters, letterSpacingFor, readsRightToLeft, trimAfterWord, visualOrder } from "./script";
import type { FxWord } from "./types";

const HINDI = "हिन्दी", TAMIL = "கேளுங்கள்", ARABIC = "مرحبا", ARABIC_2 = "بكم", ARABIC_3 = "جميعا.";
const words = (...list: string[]): FxWord[] =>
  list.map((text, i) => ({ id: `w${i}`, run: "r", text, start: 0.2 + i * 0.4, end: 0.55 + i * 0.4, highlight: false }));

describe("scripts with joined letters", () => {
  it("get no letter spacing; Latin, Cyrillic, CJK and emoji keep theirs", () => {
    for (const text of [HINDI, TAMIL, ARABIC, "עברית", "ภาษาไทย", "ខ្មែរ"]) {
      expect(joinsLetters(text), text).toBe(true);
      expect(letterSpacingFor(text, 4)).toBe(0);
    }
    for (const text of ["Größe", "Привет", "中文字幕", "안녕", "WOW ❤️ 50%"]) {
      expect(letterSpacingFor(text, 4), text).toBe(4);
      expect(directedText(text)).toBe(text);
    }
  });

  it("decode draws the word whole instead of scrambling its letters", () => {
    const scene = templateScene("decode_glitch", { words: words(HINDI, TAMIL), cues: [] });
    const p = prep(scene);
    for (const t of [0.21, 0.3, 0.6]) {
      const drawn = texts(opsAt(p, t));
      expect(new Set(drawn.map((o) => o.text)), `t=${t}`).toEqual(new Set([HINDI, TAMIL]));
      expect(drawn.every((o) => o.letterSpacing === 0)).toBe(true);
    }
    const latin = prep(templateScene("decode_glitch", { words: words("hello", "there"), cues: [] }));
    expect(texts(opsAt(latin, 0.3)).every((o) => Array.from(o.text).length === 1)).toBe(true);
    expect(texts(opsAt(latin, 0.6)).every((o) => o.letterSpacing > 0)).toBe(true);
  });

  it("captions with tracking and stickers draw it unspaced", () => {
    const slam = prep(templateScene("slam", { words: words(HINDI, "world"), cues: [] }));
    const spacing = new Map(texts(opsAt(slam, 0.5)).map((o) => [o.text, o.letterSpacing]));
    expect(spacing.get(HINDI)).toBe(0);
    expect([...spacing.values()].some((v) => v > 0)).toBe(true);
    const sticker = (text: string) => texts(stickerOps(text, 0, 0, 0, 1, "#FFFFFF", 1)).map((o) => o.letterSpacing);
    expect(sticker(TAMIL).every((v) => v === 0)).toBe(true);
    expect(sticker("HELLO").every((v) => v > 0)).toBe(true);
  });

  it("stripping punctuation keeps closing vowel signs", () => {
    expect(stripEdgePunct("“हिन्दी,”")).toBe(HINDI);
    expect(stripEdgePunct("கேளுங்கள்.")).toBe(TAMIL);
    expect(stripEdgePunct("wow❤️")).toBe("wow");
    expect(trimAfterWord("50%!", "%")).toBe("50%");
  });
});

describe("right-to-left lines", () => {
  it("run from the right, and keep runs of Latin words readable", () => {
    expect(visualOrder(["one", "two"])).toEqual([0, 1]);
    expect(visualOrder([ARABIC, ARABIC_2, ARABIC_3])).toEqual([2, 1, 0]);
    expect(visualOrder([ARABIC, ARABIC_2, ARABIC_3, "New", "York"])).toEqual([3, 4, 2, 1, 0]);
    expect(visualOrder(["the", "phrase", ARABIC, ARABIC_2, "means", "hello"])).toEqual([0, 1, 3, 2, 4, 5]);
    expect(readsRightToLeft(`Sam ${ARABIC} ${ARABIC_2}`)).toBe(true);
  });

  it.each(["kinetic_stack", "decode_glitch", "highlighter_swipe", "slam"] as const)("%s captions start on the right", (template) => {
    const p = prep(templateScene(template, { words: words(ARABIC, ARABIC_2), cues: [] }));
    const line = p.chunks[0].words;
    expect(line.map((w) => w.text)).toEqual([ARABIC, ARABIC_2]);   // still in spoken order
    expect(line[0].x).toBeGreaterThan(line[1].x + line[1].w);
    const drawn = texts(opsAt(p, 0.9));
    const xs = (text: string) => drawn.filter((o) => o.text === text).map((o) => o.x);
    expect(Math.min(...xs(ARABIC))).toBeGreaterThan(Math.max(...xs(ARABIC_2)));
  });

  it("titles start on the right too", () => {
    const block = hookBlock(`${ARABIC} ${ARABIC_2}`, 60, 40, 1000, (text, px) => text.length * px * 0.5)!;
    const [first, second] = block.lines[0].words;
    expect(first.x).toBeCloseTo(second.x + second.w + 30, 6);
    expect(first.x + first.w).toBeCloseTo(block.lines[0].w / 2, 6);
  });

  it("a title mixing Arabic and Japanese fills exactly its measured width", () => {
    const block = hookBlock(`${ARABIC} 日本語`, 60, 40, 1000, (text, px) => Array.from(text).length * px * 0.5)!;
    const { words: laid, w } = block.lines[0];
    expect(Math.min(...laid.map((word) => word.x))).toBeCloseTo(-w / 2, 6);
    expect(Math.max(...laid.map((word) => word.x + word.w))).toBeCloseTo(w / 2, 6);
    const byX = [...laid].sort((a, b) => a.x - b.x).map((word) => word.text);
    expect(byX).toEqual(["日", "本", "語", ARABIC]);
  });

  it("a highlight is swept from the right", () => {
    const cue = accent("b1.accent", "highlight", 0.2, 1.4, { text: `${ARABIC} ${ARABIC_2}` });
    const p = prep(templateScene("highlighter_swipe", { words: words(ARABIC, ARABIC_2), cues: [cue] }));
    const [first, second] = p.chunks[0].words;
    const stroke = opsAt(p, 0.5).find((o) => o.op === "path");
    expect(stroke).toBeDefined();
    const xs = stroke!.op === "path" ? stroke!.points.filter((_, i) => i % 2 === 0) : [];
    expect(Math.max(...xs)).toBeGreaterThan(first.x + first.w - 10);
    expect(Math.min(...xs)).toBeGreaterThan(second.x + second.w / 2);   // the second word is not spoken yet
  });
});

describe("fallback fonts", () => {
  it("name a font for every script the server must draw", () => {
    for (const script of ["Tamil", "Malayalam", "Gujarati", "Bengali", "Telugu", "Kannada", "Gurmukhi", "Hebrew", "Arabic", "Devanagari", "Thai"]) {
      expect(FONT_FALLBACK).toContain(`"Noto Sans ${script}"`);
    }
  });
});
