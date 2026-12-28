/** Every problem says what is wrong, where, and how to fix it, so an agent can act on it without reading the engine. */
export interface Problem {
  /** Stable kebab-case id, for example "unknown-word". */
  code: string;
  severity: "error" | "warning";
  /** Where it is: `scenes.chart1.props.title`, `templates/chart/1.html:12`. */
  where: string;
  message: string;
  /** One concrete instruction. */
  fix: string;
  /** Set when the problem belongs to one scene, which can then be dropped instead of failing the video. */
  scene?: string;
}

export function formatProblem(p: Problem): string {
  return `${p.severity} ${p.code} at ${p.where}: ${p.message}\n  fix: ${p.fix}`;
}

export class FleeceError extends Error {
  readonly problems: Problem[];
  constructor(problems: Problem | Problem[]) {
    const list = Array.isArray(problems) ? problems : [problems];
    super(list.map(formatProblem).join("\n"));
    this.name = "FleeceError";
    this.problems = list;
  }
}

export const hasErrors = (problems: Problem[]): boolean => problems.some((p) => p.severity === "error");
