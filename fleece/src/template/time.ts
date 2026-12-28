/** Time expressions inside a template: "0.4s", "250ms", "@value", "@next -0.1s". All results are integer milliseconds. */

export interface TimeRef {
  /** "value", "items.0", "item", "next", "start" or "end". */
  name?: string;
  offset: number;
}

const DURATION = /^(\d+(?:\.\d+)?|\.\d+)(ms|s)$/;
const TIME = /^@([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*)(?:\s*([+-])\s*(\S+))?$/;

export function parseDuration(text: string): number | undefined {
  const match = DURATION.exec(text.trim());
  if (!match) return undefined;
  const ms = Number(match[1]) * (match[2] === "s" ? 1000 : 1);
  return ms <= 3_600_000 ? Math.round(ms) : undefined;
}

export function parseTime(text: string): TimeRef | undefined {
  const trimmed = text.trim();
  if (!trimmed.startsWith("@")) {
    const offset = parseDuration(trimmed);
    return offset === undefined ? undefined : { offset };
  }
  const match = TIME.exec(trimmed);
  if (!match) return undefined;
  if (match[3] === undefined) return { name: match[1]!, offset: 0 };
  const offset = parseDuration(match[3]);
  if (offset === undefined) return undefined;
  return { name: match[1]!, offset: match[2] === "-" ? -offset : offset };
}
