import type { Problem } from "../errors.ts";

export const error = (code: string, where: string, message: string, fix: string, scene?: string): Problem =>
  ({ code, severity: "error", where, message, fix, ...(scene === undefined ? {} : { scene }) });

export const warning = (code: string, where: string, message: string, fix: string, scene?: string): Problem =>
  ({ ...error(code, where, message, fix, scene), severity: "warning" });

export const seconds = (t: number): string => `${Math.round(t * 100) / 100} s`;
