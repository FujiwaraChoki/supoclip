import type { PropSpec, Template } from "../types.ts";
import type { Library } from "./library.ts";
import { LIMITS } from "./limits.ts";

/** The library as short text for a model: when to use each template, its props and their limits. */
export function catalog(library: Library): string {
  const scenes = library.list("scene").map(describe);
  const captions = library.list("caption").map((t) => `${t.id}: ${t.use}`);
  return [
    "Props marked * are required. \"fact\" values must be said or shown in the video. \"lands\" props need a time in `at`; a list needs one per entry (\"items.0\", \"items.1\").",
    ...scenes,
    ...(captions.length ? [`Caption styles\n${captions.map((c) => `  ${c}`).join("\n")}`] : []),
  ].join("\n\n");
}

function describe(t: Template): string {
  return [
    `${t.id} (${t.min}-${t.max} s; ${t.regions.join(", ")})`,
    `  Use: ${t.use}`,
    ...(t.avoid ? [`  Avoid: ${t.avoid}`] : []),
    ...t.props.flatMap((p) => prop(p, "  ")),
  ].join("\n");
}

function prop(spec: PropSpec, indent: string): string[] {
  const notes = [limit(spec), spec.fact && "fact", spec.lands && "lands", spec.default !== undefined && `default ${JSON.stringify(spec.default)}`].filter(Boolean);
  const line = `${indent}${spec.name}${spec.required ? "*" : ""} (${notes.join(", ")})${spec.description ? `: ${spec.description}` : ""}`;
  return [line, ...(spec.fields ?? []).flatMap((f) => prop(f, `${indent}  `))];
}

function limit({ type, min, max, choices = [] }: PropSpec): string {
  switch (type) {
    case "text": return `text, ${min ? `${min}-` : "up to "}${max ?? LIMITS.defaultText} characters`;
    case "number": return min === undefined && max === undefined ? "number" : `number ${min ?? "any"} to ${max ?? "any"}`;
    case "choice": return choices.join(" | ");
    case "list": return `list of ${min ?? 0}-${max ?? LIMITS.defaultList}`;
    default: return type;
  }
}
