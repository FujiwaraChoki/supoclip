import { readdirSync } from "node:fs";
import type { Theme, ThemeColors } from "../types.ts";
import { FleeceError, type Problem } from "../errors.ts";
import { suggest } from "../nearest.ts";
import { packageFile } from "../package.ts";
import { readTheme } from "./files.ts";
import { FONT_FILES } from "./fonts.ts";

const COLOR_NAMES: (keyof ThemeColors)[] = ["accent", "accent2", "text", "ink", "surface", "good", "bad"];
const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i;

const builtIn = (): string[] =>
  readdirSync(packageFile("themes")).filter((f) => f.endsWith(".json")).map((f) => f.slice(0, -5)).sort();

/** A built-in theme by name, or a custom one after checking it. Throws FleeceError when it can't be used. */
export function loadTheme(theme: string | Theme | undefined = "bold"): Theme {
  if (typeof theme === "string") {
    const names = builtIn();
    if (names.includes(theme)) return JSON.parse(readTheme(`${theme}.json`)) as Theme;
    throw new FleeceError(problem("unknown-theme", "theme", `There is no theme "${theme}".`, suggest(theme, names)));
  }
  const problems = checkTheme(theme);
  if (problems.length) throw new FleeceError(problems);
  return theme;
}

export function checkColors(colors: Partial<ThemeColors>, where: string): Problem[] {
  return Object.entries(colors).flatMap(([name, value]) => {
    if (!COLOR_NAMES.includes(name as keyof ThemeColors))
      return [problem("unknown-color", `${where}.${name}`, `"${name}" is not a theme color.`, suggest(name, COLOR_NAMES))];
    if (typeof value !== "string" || !HEX.test(value))
      return [problem("bad-color", `${where}.${name}`, `${JSON.stringify(value)} is not a hex color.`, `Write ${name} as a hex color like "#FFD60A".`)];
    return [];
  });
}

function checkTheme(theme: Theme): Problem[] {
  const problems = checkColors(theme.colors ?? {}, "theme.colors");
  for (const name of COLOR_NAMES)
    if (theme.colors?.[name] === undefined)
      problems.push(problem("missing-color", `theme.colors.${name}`, `The theme has no ${name} color.`, `Add ${name}, for example "#FFD60A".`));

  if (theme.look !== undefined && !builtIn().includes(theme.look))
    problems.push(problem("unknown-look", "theme.look", `There is no look "${theme.look}".`, suggest(theme.look, builtIn())));

  const families = Object.keys(FONT_FILES);
  for (const role of ["display", "body"] as const) {
    const list = theme.fonts?.[role];
    if (typeof list !== "string") {
      problems.push(problem("missing-font", `theme.fonts.${role}`, `The theme has no ${role} font.`, `Set it to one of: ${families.join(", ")}.`));
      continue;
    }
    for (const family of list.split(",").map((f) => f.trim()))
      if (!families.includes(family))
        problems.push(problem("unknown-font", `theme.fonts.${role}`, `Fleece has no font "${family}".`, suggest(family, families)));
  }

  for (const [name, min, max] of [["radius", 0, 200], ["stroke", 0, 40], ["motion", 0.25, 4]] as const) {
    const value = theme[name];
    if (typeof value !== "number" || !(value >= min && value <= max))
      problems.push(problem("bad-theme-value", `theme.${name}`, `${name} is ${JSON.stringify(value)}.`, `Set ${name} to a number from ${min} to ${max}.`));
  }
  return problems;
}

const problem = (code: string, where: string, message: string, fix: string): Problem => ({ code, severity: "error", where, message, fix });
