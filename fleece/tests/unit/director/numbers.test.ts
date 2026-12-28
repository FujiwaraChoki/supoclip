import assert from "node:assert/strict";
import { test } from "node:test";
import { findNumbers, spokenNumbers } from "../../../src/director/numbers.ts";

const heard = (text: string, ...wanted: number[]) => {
  const { values } = spokenNumbers(text);
  for (const n of wanted) assert.ok(values.some((v) => Math.abs(v - n) < 1e-9 * Math.max(1, n)), `"${text}" should contain ${n}, got ${values.join(", ")}`);
};
const shown = (text: string) => findNumbers(text).filter((n) => !n.casual).map((n) => n.values[0]);

test("spoken numbers in every spelling", () => {
  for (const [text, ...wanted] of [
    ["one point five million dollars", 1.5e6], ["$1.5 million", 1.5e6], ["one and a half million", 1.5e6], ["a million and a half", 1.5e6], ["1.5M", 1.5e6],
    ["half a million", 5e5], ["a quarter of a million", 2.5e5], ["three quarters of a billion", 7.5e8], ["a hundred and fifty thousand", 1.5e5], ["150K", 1.5e5],
    ["nineteen ninety-nine", 1999], ["twenty twenty four", 2024], ["nineteen oh five", 1905], ["two thousand and twelve", 2012], ["one fifty", 150], ["one fifty thousand", 1.5e5],
    ["three twenty five", 3.25], ["fifteen hundred", 1500], ["two dozen", 24], ["nine one one", 911], ["the twenty-first", 21], ["tripled", 3], ["for free", 0],
    ["half", 50], ["a third of them", 33], ["three quarters", 75], ["an hour and a half", 1.5], ["point five", 0.5], ["one million, five hundred thousand", 1.5e6, 1e6],
    ["In 2020. 5 million people", 2020, 5e6], ["1,5 Millionen", 1.5e6], ["5 mil millones", 5e9], ["١٢ kites", 12],
  ] as [string, ...number[]][]) heard(text, ...wanted);
});

test("the number in front of a scale word is not a number of its own", () => {
  const { values, scaled } = spokenNumbers("it costs 150 thousand dollars");
  assert.ok(!values.includes(150));
  assert.deepEqual(scaled, [150]);
});

test("numbers in shown text", () => {
  for (const [text, ...wanted] of [
    ["$150,000", 150000], ["$1.5M", 1.5e6], ["5M+", 5e6], ["24/7", 24, 7], ["12.10.2024", 12, 10, 2024], ["10x", 10], ["x3", 3], ["100km/h", 100], ["$1'000", 1000], ["1 000 000", 1e6], ["2 kites", 2],
    ["Two million", 2e6], ["1️⃣ Think"], ["B2B"], ["No one knows"], ["First try"], ["thousands of kites"], [""],
  ] as [string, ...number[]][]) assert.deepEqual(shown(text), wanted, text);
  assert.deepEqual(findNumbers("1.500")[0]?.values, [1500, 1.5]);
  assert.deepEqual(findNumbers("5m deep")[0]?.values, [5e6, 5]);
});

test("any text is read without getting stuck", () => {
  const words = ["and", "a", "of", "half", "hundred", "million", "point", "oh", "3", "1,5", "quarter", "dozen", "two", "k", ".", "third"];
  let seed = 7;
  for (let i = 0; i < 3000; i++) {
    const text = Array.from({ length: 8 }, () => words[(seed = (seed * 1103515245 + 12345) % 2147483648) % words.length]).join(" ");
    for (const n of spokenNumbers(text).values) assert.ok(Number.isFinite(n), text);
  }
});
