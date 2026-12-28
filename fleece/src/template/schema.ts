import type { PropSpec, Template } from "../types.ts";
import { LIMITS } from "./limits.ts";

/** JSON Schema for the props of one template, for models and editors. */
export function propsSchema(t: Template): Record<string, unknown> {
  return objectSchema(t.props);
}

function objectSchema(specs: PropSpec[]): Record<string, unknown> {
  return {
    type: "object",
    properties: Object.fromEntries(specs.map((spec) => [spec.name, propSchema(spec)])),
    required: specs.filter((s) => s.required && s.default === undefined).map((s) => s.name),
    additionalProperties: false,
  };
}

function propSchema(spec: PropSpec): Record<string, unknown> {
  const description = [spec.description, spec.fact && "Must be said or shown in the video."].filter(Boolean).join(" ");
  return {
    ...typeSchema(spec),
    ...(description && { description }),
    ...(spec.default !== undefined && { default: spec.default }),
  };
}

function typeSchema(spec: PropSpec): Record<string, unknown> {
  const { min, max } = spec;
  switch (spec.type) {
    case "text": return { type: "string", minLength: min ?? (spec.required ? 1 : 0), maxLength: max ?? LIMITS.defaultText };
    case "number": return { type: "number", ...(min !== undefined && { minimum: min }), ...(max !== undefined && { maximum: max }) };
    case "boolean": return { type: "boolean" };
    case "choice": return { type: "string", enum: spec.choices ?? [] };
    case "color": return { type: "string", pattern: "^(#[0-9A-Fa-f]{6}|var\\(--(accent2?|text|ink|surface|good|bad)\\))$" };
    case "emoji": return { type: "string", minLength: 1, maxLength: 16 };
    case "image": return { type: "string", minLength: 1 };
    case "list": return { type: "array", minItems: min ?? 0, maxItems: max ?? LIMITS.defaultList, items: objectSchema(spec.fields ?? []) };
  }
}
