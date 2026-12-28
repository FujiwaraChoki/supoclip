/** Names inside a template: which prop a path means, what it is worth, and whether a condition holds. */
import type { PropSpec } from "../types.ts";
import { suggest } from "../nearest.ts";

export type Values = Record<string, unknown>;

export interface Loop {
  list: PropSpec;
  /** Path of the list, for landing times: "items", or "items.0.points" when nested. */
  path: string;
  index: number;
  count: number;
  entry: Values;
}

export interface Scope {
  props: PropSpec[];
  /** Normalised props: no prototype, only declared names. Empty while a template is only being checked. */
  values: Values;
  /** Innermost last. `item`, `index` and `n` mean the innermost loop. */
  loops: Loop[];
}

const PATH = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)?$/;

/** What a path refers to, or a sentence saying why it refers to nothing. */
export type Ref = { spec: PropSpec } | { counter: "index" | "n" };
export type Lookup = Ref | { problem: string; fix: string };

export function resolveRef(path: string, scope: Scope): Lookup {
  const loop = scope.loops.at(-1);
  const names = scope.props.map((p) => p.name);
  if (!PATH.test(path)) {
    return { problem: `"${path.slice(0, 60)}" is not a name.`, fix: "Write only a prop name, item.<field>, index or n; expressions are not supported." };
  }
  const [head, field] = path.split(".") as [string, string?];
  if (head === "index" || head === "n" || head === "item") {
    if (!loop) return { problem: `"${path}" only exists inside each.`, fix: `Add each="<list prop>" to this element or one around it.` };
    if (head !== "item") return field === undefined ? { counter: head } : { problem: `"${head}" has no fields.`, fix: `Write ${head}.` };
    const fields = loop.list.fields ?? [];
    const spec = fields.find((f) => f.name === field);
    if (spec) return { spec };
    const options = fields.map((f) => `item.${f.name}`);
    return { problem: `"${path}" is not a field of ${loop.list.name}.`, fix: suggest(path, options) };
  }
  const spec = scope.props.find((p) => p.name === head);
  if (!spec) return { problem: `There is no prop "${head}".`, fix: `${suggest(head, names)} Or declare <prop name="${head}">.` };
  if (field !== undefined) return { problem: `"${path}": fields are only reachable inside each.`, fix: `Use each="${head}" and {{item.${field}}}.` };
  return { spec };
}

/** The value of a path that resolveRef accepted. */
export function valueOf(path: string, scope: Scope): unknown {
  const loop = scope.loops.at(-1);
  if (path === "index") return loop?.index;
  if (path === "n") return loop && loop.index + 1;
  if (path.startsWith("item.")) return loop?.entry[path.slice(5)];
  return scope.values[path];
}

// ───────────────────────────── Conditions ─────────────────────────────

export interface Condition {
  negated: boolean;
  path: string;
  compare?: { equal: boolean; right: { path: string } | { literal: string | number | boolean } };
}

const CONDITION = /^(!?)\s*([\w.]+)(?:\s*(==|!=)\s*(.+))?$/s;

export function parseCondition(text: string): Condition | undefined {
  const match = CONDITION.exec(text.trim());
  if (!match) return undefined;
  const [, bang, path, operator, right] = match as unknown as [string, string, string, string?, string?];
  if (operator === undefined || right === undefined) return { negated: bang === "!", path };
  if (bang) return undefined;
  const operand = parseOperand(right.trim());
  return operand && { negated: false, path, compare: { equal: operator === "==", right: operand } };
}

function parseOperand(text: string): { path: string } | { literal: string | number | boolean } | undefined {
  const quoted = /^'([^']*)'$|^"([^"]*)"$/.exec(text);
  if (quoted) return { literal: quoted[1] ?? quoted[2] ?? "" };
  if (/^-?\d+(\.\d+)?$/.test(text)) return { literal: Number(text) };
  if (text === "true" || text === "false") return { literal: text === "true" };
  return PATH.test(text) ? { path: text } : undefined;
}

export function holds(condition: Condition, scope: Scope): boolean {
  const left = valueOf(condition.path, scope);
  if (!condition.compare) return truthy(left) !== condition.negated;
  const { equal, right } = condition.compare;
  const other = "path" in right ? valueOf(right.path, scope) : right.literal;
  return same(left, other) === equal;
}

/** Empty text, an empty list, false and missing are false. The number 0 is a value, so it is true. */
const truthy = (value: unknown): boolean => value !== undefined && value !== "" && value !== false && !(Array.isArray(value) && value.length === 0);

/** A choice of "1" and the number 1 are the same thing to someone writing a template. */
const same = (a: unknown, b: unknown): boolean => a !== undefined && b !== undefined && !Array.isArray(a) && !Array.isArray(b) && String(a) === String(b);

// ───────────────────────────── Placeholders ─────────────────────────────

const PLACEHOLDER = /\{\{([^{}]*)\}\}/g;

export const placeholders = (text: string): string[] => [...text.matchAll(PLACEHOLDER)].map((m) => m[1]!.trim());

/** True when braces are left that are not a complete {{name}}. */
export const hasStrayBraces = (text: string): boolean => text.replace(PLACEHOLDER, "").includes("{{");

/** One pass only: a prop that itself contains "{{other}}" stays exactly as written. */
export function fill(text: string, value: (path: string) => string): string {
  return text.replace(PLACEHOLDER, (_, path: string) => value(path.trim()));
}
