import type { ParseArgsConfig } from "node:util";
import type { Problem } from "../errors.ts";

export type Values = Record<string, string | boolean | string[] | undefined>;

export interface Outcome {
  /** What --json prints, next to `ok` and `problems`. */
  data: Record<string, unknown>;
  /** What a person reads. */
  text?: string;
  problems?: Problem[];
  /** Exit code 1. By default when there is an error among the problems. */
  failed?: boolean;
}

export interface Command {
  /** Arguments after the name of the command. */
  usage: string;
  summary: string;
  options?: Record<string, { type: "string" | "boolean"; short?: string; /** May be given several times. */ multiple?: true; /** "" means something. */ empty?: true; help: string }>;
  /** At least and at most this many arguments. */
  arity: [number, number];
  examples: string[];
  run(args: string[], values: Values, signal: AbortSignal): Promise<Outcome>;
}

export const parseConfig = (command: Command): NonNullable<ParseArgsConfig["options"]> => ({
  json: { type: "boolean" }, help: { type: "boolean", short: "h" },
  ...Object.fromEntries(Object.entries(command.options ?? {}).map(([name, { type, short, multiple }]) => [name, { type, ...(short ? { short } : {}), ...(multiple ? { multiple } : {}) }])),
});

export const usageProblem = (message: string, fix: string): Problem => ({ code: "usage", severity: "error", where: "command line", message, fix });
