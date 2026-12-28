import type { Problem } from "../errors.ts";
import { suggest } from "../nearest.ts";
import { error } from "./problems.ts";

/** Small building blocks for checking untrusted JSON. A check reports what is wrong and never throws, and its `schema` says the same as JSON Schema. */
export interface Spot { where: string; scene?: string; problems: Problem[] }
export type Schema = Record<string, unknown>;
export interface Check { (value: unknown, spot: Spot): void; schema: Schema }

export const check = (schema: Schema, run: (value: unknown, spot: Spot) => void): Check => Object.assign(run, { schema });

export const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
export const inside = (spot: Spot, key: string | number): Spot => ({ ...spot, where: spot.where === "" ? String(key) : `${spot.where}.${key}` });
export const report = (spot: Spot, code: string, message: string, fix: string): void => {
  spot.problems.push(error(code, spot.where || "project", message, fix, spot.scene));
};

/** A value as it is quoted in a message. */
export const show = (v: unknown): string => {
  const text = JSON.stringify(v) ?? String(v);
  return text.length > 60 ? `${text.slice(0, 57)}...` : text;
};

export function number(min: number, max: number, options: { whole?: boolean } = {}): Check {
  const kind = options.whole ? "a whole number" : "a number";
  return check({ type: options.whole ? "integer" : "number", minimum: min, maximum: max }, (v, spot) => {
    if (typeof v !== "number" || !(v >= min && v <= max) || (options.whole && !Number.isInteger(v))) {
      report(spot, "bad-value", `${show(v)} is not ${kind} from ${min} to ${max}.`, `Write ${kind} from ${min} to ${max}, without quotes or units.`);
    }
  });
}

/** Every text has a length it must not exceed: some checks take time that grows faster than the text. */
export function text(max: number, options: { filled?: boolean } = {}): Check {
  return check({ type: "string", ...(options.filled ? { minLength: 1 } : {}), maxLength: max }, (v, spot) => {
    if (typeof v !== "string") report(spot, "bad-value", `${show(v)} is not text.`, "Write it in quotes.");
    else if (options.filled && v.trim() === "") report(spot, "bad-value", "The text is empty.", "Write a text that is not empty.");
    else if (v.length > max) report(spot, "too-long", `${show(v)} has ${v.length} characters.`, `Use at most ${max}.`);
  });
}

export const boolean = check({ type: "boolean" }, (v, spot) => {
  if (typeof v !== "boolean") report(spot, "bad-value", `${show(v)} is not true or false.`, "Write true or false, without quotes.");
});

export function oneOf(choices: readonly string[]): Check {
  return check({ enum: [...choices] }, (v, spot) => {
    if (typeof v !== "string" || !choices.includes(v)) report(spot, "bad-value", `${show(v)} is not one of the choices.`, suggest(String(v), [...choices]));
  });
}

export function matching(pattern: RegExp, what: string, fix: string): Check {
  return check({ type: "string", pattern: pattern.source, description: fix }, (v, spot) => {
    if (typeof v !== "string" || !pattern.test(v)) report(spot, "bad-value", `${show(v)} is not ${what}.`, fix);
  });
}

/** Up to `max` entries. Stops after a few problems: a transcript in the wrong shape would otherwise report every word. */
export function list(max: number, entry: Check, options: { min?: number; most?: number } = {}): Check {
  return check({ type: "array", ...(options.min ? { minItems: options.min } : {}), maxItems: max, items: entry.schema }, (v, spot) => {
    if (!Array.isArray(v)) return report(spot, "bad-value", `${show(v)} is not a list.`, "Write a list in square brackets.");
    if (v.length > max) return report(spot, "too-many", `The list has ${v.length} entries.`, `Use at most ${max}.`);
    if (v.length < (options.min ?? 0)) return report(spot, "bad-value", "The list is empty.", "Add at least one entry.");
    const before = spot.problems.length;
    for (const [i, value] of v.entries()) {
      entry(value, inside(spot, i));
      if (spot.problems.length - before >= (options.most ?? 5)) return;
    }
  });
}

export function record(max: number, entry: Check): Check {
  return check({ type: "object", maxProperties: max, additionalProperties: entry.schema }, (v, spot) => {
    if (!isObject(v)) return report(spot, "bad-value", `${show(v)} is not an object.`, "Write an object in curly brackets.");
    const entries = Object.entries(v);
    if (entries.length > max) return report(spot, "too-many", `The object has ${entries.length} entries.`, `Use at most ${max}.`);
    for (const [key, value] of entries) entry(value, inside(spot, key));
  });
}

export function object(fields: Record<string, Check>, required: string[] = []): Check {
  const properties = Object.fromEntries(Object.entries(fields).map(([name, field]) => [name, field.schema]));
  return check({ type: "object", properties, required, additionalProperties: false }, (v, spot) => {
    if (!isObject(v)) return report(spot, "bad-value", `${show(v)} is not an object.`, `Write an object with: ${Object.keys(fields).join(", ")}.`);
    for (const [key, entry] of Object.entries(v)) {
      if (entry === undefined) continue;
      if (Object.hasOwn(fields, key)) fields[key]!(entry, inside(spot, key));
      else report(inside(spot, key), "unknown-key", `"${key}" is not known here.`, suggest(key, Object.keys(fields).filter((name) => v[name] === undefined)));
    }
    for (const key of required) {
      if (v[key] === undefined) report(inside(spot, key), "missing-key", `"${key}" is missing.`, `Add "${key}".`);
    }
  });
}

/** True when something is nested so deeply that JSON.stringify and structuredClone would run out of stack. */
export function tooDeep(value: unknown, most: number): boolean {
  const left = [{ value, depth: 0 }];
  for (let next = left.pop(); next; next = left.pop()) {
    if (typeof next.value !== "object" || next.value === null) continue;
    if (next.depth > most) return true;
    for (const inner of Object.values(next.value)) left.push({ value: inner, depth: next.depth + 1 });
  }
  return false;
}
