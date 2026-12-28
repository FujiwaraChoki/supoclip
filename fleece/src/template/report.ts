import type { Problem } from "../errors.ts";

const MAX_PROBLEMS = 50;

/** Collects problems. Capped, because a hostile file could otherwise produce one per byte. */
export class Report {
  readonly problems: Problem[] = [];
  readonly scene: string | undefined;

  constructor(scene?: string) {
    this.scene = scene;
  }

  error(code: string, where: string, message: string, fix: string): void {
    this.add({ code, severity: "error", where, message, fix });
  }

  warn(code: string, where: string, message: string, fix: string): void {
    this.add({ code, severity: "warning", where, message, fix });
  }

  get failed(): boolean {
    return this.problems.some((p) => p.severity === "error");
  }

  private add(problem: Problem): void {
    if (this.problems.some((p) => p.code === problem.code && p.where === problem.where && p.message === problem.message)) return;
    // Past the cap only the first error still matters: it must never be hidden behind warnings.
    if (this.problems.length >= MAX_PROBLEMS && (problem.severity === "warning" || this.failed)) return;
    this.problems.push(this.scene === undefined ? problem : { ...problem, scene: this.scene });
  }
}
