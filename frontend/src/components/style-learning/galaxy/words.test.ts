import { expect, it } from "vitest";

import { fitWords, LINE_HEIGHT, readingTime } from "./words";

// Every character half as wide as it is high, Chinese ones as wide.
const measure = (text: string) => [...text].reduce((sum, character) => sum + (character > "\u2e80" ? 1 : 0.5), 0);
const fits = (text: string, box: { width: number; height: number; size: number }) => {
  const { rows, size } = fitWords(text, measure, box);
  for (const row of rows) expect(measure(row) * size).toBeLessThanOrEqual(box.width + 0.01);
  expect(rows.length * LINE_HEIGHT * size).toBeLessThanOrEqual(box.height + 0.01);
  return { rows, size };
};

it("sets a short sentence on one row, as large as allowed", () => {
  expect(fits("Big captions, green word.", { width: 1000, height: 100, size: 50 })).toEqual({ rows: ["Big captions, green word."], size: 50 });
});

it("wraps a long sentence into even rows and never spills out, down to a phone", () => {
  const long = "Your captions sit at the bottom, in small letters on a dark box, and the word you say turns yellow every single time you say it.";
  for (const box of [{ width: 1000, height: 100, size: 50 }, { width: 340, height: 96, size: 30 }, { width: 280, height: 60, size: 30 }]) {
    const { rows, size } = fits(long, box);
    expect(rows.join(" ")).toBe(long);
    expect(size).toBeGreaterThan(8);
    const widths = rows.map(measure);
    expect(Math.min(...widths)).toBeGreaterThan(Math.max(...widths) * 0.5);
  }
});

it("breaks Chinese without spaces, and never starts a row with closing punctuation", () => {
  const text = "这几个片段都用了大号字幕，正在说的词会变成绿色，标题放在画面最上方。";
  const { rows } = fits(text, { width: 340, height: 96, size: 30 });
  expect(rows.length).toBeGreaterThan(1);
  expect(rows.join("")).toBe(text);
  for (const row of rows) expect(row).not.toMatch(/^[，。]/);
});

it("breaks a word that is longer than the box, and cuts an endless text", () => {
  fits("Donaudampfschifffahrtsgesellschaftskapitänsmützenabzeichen", { width: 200, height: 90, size: 30 });
  expect(fits("word ".repeat(200), { width: 900, height: 100, size: 40 }).rows.at(-1)).toMatch(/…$/);
  expect(fitWords("  ", measure, { width: 100, height: 100, size: 30 }).rows).toEqual([]);
});

it("gives longer sentences more time, within limits", () => {
  expect(readingTime("Hi.")).toBe(1600);
  expect(readingTime("The quiet ones run longer than the others do.")).toBeGreaterThan(2500);
  expect(readingTime("标题放在画面最上方，字幕很小")).toBeGreaterThan(readingTime("Fourteen chars"));
  expect(readingTime("word ".repeat(80))).toBe(6500);
});
