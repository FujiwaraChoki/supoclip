import test from "node:test";
import assert from "node:assert/strict";
import { FleeceError } from "../../../src/errors.ts";
import type { Theme } from "../../../src/types.ts";
import { loadTheme } from "../../../src/runtime/index.ts";

const problemsOf = (theme: unknown) => {
  try {
    loadTheme(theme as Theme);
  } catch (error) {
    assert.ok(error instanceof FleeceError);
    return error.problems;
  }
  return [];
};

test("bold is the default, and every built-in theme passes the checks for custom ones", () => {
  assert.equal(loadTheme(undefined).name, "bold");
  for (const name of ["bold", "clean", "neon"]) assert.deepEqual(problemsOf(loadTheme(name)), [], name);
});

test("a look has to be the name of a built-in theme", () => {
  const [problem] = problemsOf({ ...loadTheme("clean"), look: "claen" });
  assert.equal(problem?.code, "unknown-look");
  assert.equal(problem?.fix, 'Use "clean".');
});

test("changing a loaded theme does not change the next one loaded", () => {
  loadTheme("bold").colors.accent = "#000000";
  assert.notEqual(loadTheme("bold").colors.accent, "#000000");
});

test("a misspelled theme gets the nearest name", () => {
  const [problem] = problemsOf("nean");
  assert.equal(problem?.code, "unknown-theme");
  assert.match(problem!.fix, /^Use "neon"/);
});

test("a custom theme reports everything wrong at once, each with its place", () => {
  const bold = loadTheme("bold");
  const { bad: _, ...colors } = bold.colors;
  const problems = problemsOf({ ...bold, motion: 0, fonts: { display: "Antonn", body: "Inter, Poppins" }, colors: { ...colors, accent: "red; background: url(x)", acent2: "#fff" } });
  assert.deepEqual(problems.map((p) => [p.code, p.where]).sort(), [
    ["bad-color", "theme.colors.accent"],
    ["bad-theme-value", "theme.motion"],
    ["missing-color", "theme.colors.bad"],
    ["unknown-color", "theme.colors.acent2"],
    ["unknown-font", "theme.fonts.display"],
  ]);
  assert.match(problems.find((p) => p.code === "unknown-color")!.fix, /"accent2"/);
  assert.match(problems.find((p) => p.code === "unknown-font")!.fix, /"Anton"/);
});

test("a theme with missing parts is reported, not crashed on", () => {
  assert.ok(problemsOf({ name: "empty" }).length > 7);
});
