import type { Library } from "../../../src/template/index.ts";
import type { Project, PropSpec, Template } from "../../../src/types.ts";

/** One word every 0.4 seconds, and `rest` seconds after the last. */
export function projectSaying(speech: string, rest = 0): Project {
  const words = speech.split(/\s+/).filter(Boolean).map((text, i) => ({ text, start: i * 0.4, end: i * 0.4 + 0.36 }));
  return { fleece: 1, sources: { main: { path: "/media/talk.mp4", words } }, clips: [{ from: 0, to: Math.max(2, words.length * 0.4 + rest) }] };
}

const prop = (name: string, type: PropSpec["type"], rest: Partial<PropSpec> = {}): PropSpec => ({ name, type, required: false, description: `The ${name}.`, fact: false, lands: false, ...rest });

function template(name: string, props: PropSpec[], rest: Partial<Template> = {}): Template {
  return {
    id: `${name}@1`, name, version: 1, kind: "scene", use: `When ${name} fits.`, min: 1.2, max: 6, hold: 0.6, verbatim: false, regions: ["top", "center", "bottom"], props,
    example: { props: {}, duration: 3 }, sha256: "", css: "", html: "", ...rest,
  };
}

const templates = [
  template("stat", [
    prop("value", "text", { required: true, fact: true, lands: true, max: 24 }), prop("label", "text", { fact: true, max: 24 }), prop("note", "text", { max: 20 }), prop("share", "number", { fact: true }),
    prop("items", "list", { min: 1, max: 4, fields: [prop("label", "text", { fact: true, max: 20 })] }),
  ]),
  template("steps", [
    prop("title", "text", { max: 20 }),
    prop("items", "list", { required: true, min: 2, max: 3, lands: true, fields: [prop("label", "text", { required: true, max: 18 }), prop("emoji", "emoji"), prop("done", "boolean")] }),
  ]),
  template("versus", [prop("left", "text", { required: true, max: 18, lands: true }), prop("right", "text", { required: true, max: 18, lands: true })]),
  template("hook", [prop("before", "text", { required: true, max: 34 }), prop("key", "text", { required: true, max: 12, lands: true }), prop("after", "text", { max: 26 })], { max: 4, verbatim: true }),
  template("quote", [prop("text", "text", { required: true, max: 60 })], { verbatim: true }),
  template("caption-pop", [], { kind: "caption" }),
];

export const library: Library = {
  get: (id) => templates.find((t) => t.id === id),
  list: (kind) => templates.filter((t) => kind === undefined || t.kind === kind),
  all: () => templates,
};
