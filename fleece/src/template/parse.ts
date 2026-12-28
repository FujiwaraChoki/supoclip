/** Reads a template file. A template that comes back without errors is safe to render and can always be filled in. */
import { createHash } from "node:crypto";
import { type DefaultTreeAdapterTypes, parseFragment, serialize } from "parse5";
import { type Problem, hasErrors } from "../errors.ts";
import type { PropSpec, PropType, RegionName, Template } from "../types.ts";
import { SVG, elementFix } from "./allowed.ts";
import { checkScene } from "./check.ts";
import { type CssFacts, checkCss } from "./css.ts";
import { expandTemplate } from "./expand.ts";
import { LIMITS } from "./limits.ts";
import { countCharacters, readProps } from "./props.ts";
import { suggest } from "../nearest.ts";
import { Report } from "./report.ts";
import { parseDuration } from "./time.ts";

type Element = DefaultTreeAdapterTypes.Element;

const TYPES: PropType[] = ["text", "number", "boolean", "choice", "color", "emoji", "image", "list"];
const REGIONS: RegionName[] = ["top", "center", "bottom", "full"];

/** Names that already mean something in templates or on <scene> in video.html. */
const RESERVED = new Set([
  "item", "index", "n", "next", "start", "end", "true", "false",
  "use", "from", "to", "at", "region", "id", "evidence", "accent",
  ...Object.getOwnPropertyNames(Object.prototype).map((name) => name.toLowerCase()),
]);

const VOID = new Set(["br", "wbr", "img"]);

export function parseTemplate(source: string, file?: string): { template?: Template; problems: Problem[] } {
  const out = new Report();
  const template = new TemplateReader(source, file, out).read();
  if (!template || out.failed) return { problems: out.problems };
  const problems = [...out.problems, ...tryExample(template)];
  return hasErrors(problems) ? { problems } : { template, problems };
}

/** The example must work as written: it is what docs, previews and golden frames show. */
function tryExample(t: Template): Problem[] {
  const { props, at = {}, duration } = t.example;
  const { problems } = expandTemplate(t, { props, anchors: at, duration, where: `${t.file ?? "template"} example` });
  return problems.slice(0, 20);
}

class TemplateReader {
  readonly source: string;
  readonly file: string | undefined;
  readonly out: Report;
  readonly place: (line: number) => string;

  constructor(source: string, file: string | undefined, out: Report) {
    this.source = source;
    this.file = file;
    this.out = out;
    this.place = (line) => `${file ?? "template"}:${line}`;
  }

  read(): Template | undefined {
    const { source, out, place } = this;
    if (Buffer.byteLength(source) > LIMITS.sourceBytes) {
      out.error("template-too-big", place(1), `The file is larger than ${LIMITS.sourceBytes / 1024} KB.`, "Simplify it; pictures belong in image props.");
      return undefined;
    }
    const control = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/.exec(source);
    if (control) {
      out.error("bad-character", place(source.slice(0, control.index).split("\n").length), "The file contains an invisible control character.", "Delete it.");
      return undefined;
    }

    const parts = this.topLevel();
    // A part that is never closed swallows the rest of the file; everything else would be a consequence.
    for (const part of [...parts.values()].flat()) this.closed(part, false);
    if (out.problems.some((p) => p.code === "unclosed-tag")) return undefined;
    const info = this.single(parts, "template-info");
    const scene = this.single(parts, "scene");
    const example = this.single(parts, "example");
    const style = parts.get("style")?.[0];
    if ((parts.get("style")?.length ?? 0) > 1) this.single(parts, "style");
    if (!info || !scene || !example) return undefined;

    const header = this.header(info);
    const props = this.props(parts.get("prop") ?? []);
    if (header?.kind === "caption") this.captionProps(props, info);
    const css = this.style(style);
    this.closed(scene);
    checkScene(scene, { props, css, place, out });
    const parsedExample = this.example(example);
    if (!header || !parsedExample || out.failed) return undefined;
    clean(scene);
    return {
      ...header,
      id: `${header.name}@${header.version}`,
      props,
      example: parsedExample,
      sha256: hashSource(source),
      css: css.text,
      html: serialize(scene).trim(),
      ...(this.file !== undefined && { file: this.file }),
    };
  }

  /** Splits the file into its parts and refuses anything else, so nothing can hide between them. */
  private topLevel(): Map<string, Element[]> {
    const parts = new Map<string, Element[]>();
    const fragment = parseFragment(this.source, {
      sourceCodeLocationInfo: true,
      onParseError: (error) => {
        if (error.code === "duplicate-attribute") {
          this.out.error("duplicate-attribute", this.place(error.startLine), "An attribute is written twice, and the second one is ignored.", "Keep one of them.");
        }
      },
    });
    for (const node of fragment.childNodes) {
      const line = node.sourceCodeLocation?.startLine ?? 1;
      if ("tagName" in node) {
        const known = ["template-info", "prop", "example", "style", "scene"];
        if (known.includes(node.tagName)) parts.set(node.tagName, [...(parts.get(node.tagName) ?? []), node]);
        else this.out.error("element-not-allowed", this.place(line), `<${node.tagName.slice(0, 60)}> cannot stand here.`, "Put drawn elements inside <scene>. At the top level use only <template-info>, <prop>, <example>, <style> and <scene>.");
      } else if (node.nodeName === "#text" && (node as DefaultTreeAdapterTypes.TextNode).value.trim()) {
        this.out.error("stray-text", this.place(line), "There is text outside the parts of the template.", "Move it into <scene>, or into a comment.");
      }
    }
    return parts;
  }

  private single(parts: Map<string, Element[]>, name: string): Element | undefined {
    const [first, second] = parts.get(name) ?? [];
    if (!first) this.out.error("missing-part", this.place(1), `The template has no <${name}>.`, name === "example" ? 'Add <example duration="3">{ "props": { ... }, "at": { ... } }</example>.' : `Add <${name}>...</${name}>.`);
    if (second) this.out.error("duplicate-part", this.line(second), `There is more than one <${name}>.`, "Merge them into one.");
    return first;
  }

  private header(el: Element): Omit<Template, "id" | "sha256" | "css" | "html" | "example" | "props"> | undefined {
    const a = this.attributes(el, ["name", "version", "kind", "min", "max", "hold", "verbatim", "regions", "use", "avoid"]);
    const { out } = this;
    const where = this.line(el);
    const name = a.get("name") ?? "";
    if (!/^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(name) || name.length > 40) out.error("bad-template-name", where, `"${name}" is not a template name.`, 'Write name="..." with lowercase letters, digits and single hyphens.');
    const version = a.get("version") ?? "";
    if (!/^[1-9]\d{0,3}$/.test(version)) out.error("bad-version", where, `version="${version}" is not a version.`, 'Write a whole number: version="1".');
    const kind = a.get("kind") ?? "scene";
    if (kind !== "scene" && kind !== "caption") out.error("bad-kind", where, `kind="${kind}" does not exist.`, suggest(kind, ["scene", "caption"]));
    const min = parseDuration(a.get("min") ?? "1s");
    const max = parseDuration(a.get("max") ?? "8s");
    if (min === undefined || max === undefined || min <= 0 || max < min) out.error("bad-time", where, "min and max are not a range of times.", 'Write for example min="1.2s" max="6s".');
    const hold = parseDuration(a.get("hold") ?? "0.6s");
    if (hold === undefined || hold > (max ?? 0)) out.error("bad-time", where, `hold="${a.get("hold")?.slice(0, 40)}" is not a length of time within max.`, 'Write for example hold="1.5s".');
    const regions = (a.get("regions") ?? "top center bottom").split(/\s+/).filter(Boolean);
    for (const region of regions) if (!REGIONS.includes(region as RegionName)) out.error("bad-region", where, `There is no region "${region}".`, suggest(region, REGIONS));
    if (!regions.length) out.error("bad-region", where, "regions is empty.", `Use one or more of: ${REGIONS.join(", ")}.`);
    const use = a.get("use")?.trim();
    if (!use) out.error("missing-use", where, "The template does not say when to use it.", 'Add use="..." with one sentence; it is what the AI chooses by.');
    const avoid = a.get("avoid")?.trim();
    if (out.failed) return undefined;
    return { name, version: Number(version), kind: kind as "scene" | "caption", use: use!, ...(avoid && { avoid }), min: min! / 1000, max: max! / 1000, hold: hold! / 1000, verbatim: a.has("verbatim"), regions: [...new Set(regions)] as RegionName[] };
  }

  /** Captions are filled in by the engine, which has nothing but words. */
  private captionProps(props: PropSpec[], info: Element): void {
    const words = props.find((p) => p.name === "words" && p.type === "list" && p.lands);
    const field = (name: string, type: PropType) => words?.fields?.some((f) => f.name === name && f.type === type);
    const extra = [...props, ...(words?.fields ?? [])].find((p) => p.required && p.name !== "words" && p.name !== "text");
    if (field("text", "text") && field("key", "boolean") && !extra) return;
    this.out.error("caption-props", this.line(info), extra ? `Nothing fills in the required prop "${extra.name}" of a caption template.` : "A caption template needs the list of its words.",
      extra ? "Remove required." : 'Add <prop name="words" type="list" required lands> with a <prop name="text" type="text" required> and a <prop name="key" type="boolean"> inside.');
  }

  private props(elements: Element[], parent?: string): PropSpec[] {
    const specs: PropSpec[] = [];
    for (const el of elements) {
      const spec = this.prop(el, parent);
      if (specs.some((s) => s.name === spec.name)) this.out.error("duplicate-prop", this.line(el), `The prop "${spec.name}" is declared twice.`, "Rename or remove one of them.");
      specs.push(spec);
    }
    return specs;
  }

  private prop(el: Element, parent?: string): PropSpec {
    const { out } = this;
    const where = this.line(el);
    if (parent) this.closed(el, false);
    const a = this.attributes(el, ["name", "type", "min", "max", "required", "default", "choices", "fact", "lands"]);
    const name = a.get("name") ?? "";
    if (!/^[a-z][a-z0-9_]*$/.test(name) || name.length > 40) out.error("bad-prop-name", where, `"${name.slice(0, 60)}" is not a prop name.`, "Use lowercase letters, digits and _, starting with a letter.");
    else if (RESERVED.has(name)) out.error("reserved-name", where, `"${name}" already has a meaning in templates or on <scene>.`, `Choose another name, such as "${name === "id" ? "label" : `${name}_text`}".`);
    const type = (a.get("type") ?? "text") as PropType;
    if (!TYPES.includes(type)) out.error("bad-prop-type", where, `There is no prop type "${type.slice(0, 60)}".`, suggest(type, TYPES));

    const spec: PropSpec = { name, type, required: a.has("required"), description: this.description(el), fact: a.has("fact"), lands: a.has("lands") };
    this.range(spec, a, where);
    if (type === "choice") {
      spec.choices = (a.get("choices") ?? "").split(/[\s,]+/).filter(Boolean);
      if (spec.choices.length < 2 || spec.choices.some((c) => !/^[\w-]+$/.test(c))) out.error("bad-choices", where, `The choices of "${name}" are missing or not plain words.`, 'Write at least two: choices="left right".');
    } else if (a.has("choices")) out.error("bad-choices", where, `Only type="choice" has choices.`, 'Add type="choice", or remove choices.');

    const fields = el.childNodes.filter((n): n is Element => "tagName" in n && n.tagName === "prop");
    if (type === "list") {
      if (!fields.length) out.error("list-without-fields", where, `The list "${name}" does not say what an entry looks like.`, 'Put a <prop name="label" ...></prop> for each field inside it.');
      if (parent?.includes(".")) out.error("list-too-deep", where, "Lists can only be nested once.", "Flatten the list.");
      spec.fields = this.props(fields, parent ? `${parent}.${name}` : name);
    } else if (fields.length) out.error("fields-without-list", where, `Only type="list" can contain props; "${name}" is ${type}.`, `Close it with </prop>, or make it type="list".`);
    if (parent && spec.lands && type !== "list") {
      out.error("field-lands", where, `Fields of a list land together with their entry.`, `Remove lands here and add it to <prop name="${parent.split(".").at(-1)}">.`);
    }
    if (a.has("default")) this.default(spec, a.get("default")!, where);
    return spec;
  }

  private range(spec: PropSpec, a: Map<string, string>, where: string): void {
    const { out } = this;
    for (const key of ["min", "max"] as const) {
      const text = a.get(key);
      if (text === undefined) continue;
      const value = Number(text);
      if (!["text", "number", "list"].includes(spec.type)) out.error("bad-range", where, `${key} means nothing for type ${spec.type}.`, `Remove ${key}.`);
      else if (text.trim() === "" || !Number.isFinite(value) || (spec.type !== "number" && (!Number.isInteger(value) || value < 0))) out.error("bad-range", where, `${key}="${text.slice(0, 40)}" is not a valid limit.`, "Use a plain number.");
      else spec[key] = value;
    }
    const ceiling = spec.type === "text" ? LIMITS.text : spec.type === "list" ? LIMITS.listEntries : Infinity;
    if ((spec.max ?? 0) > ceiling) out.error("bad-range", where, `max="${spec.max}" is more than the engine allows.`, `Use at most ${ceiling}.`);
    if (spec.min !== undefined && spec.max !== undefined && spec.min > spec.max) out.error("bad-range", where, "min is larger than max.", "Swap them.");
  }

  private default(spec: PropSpec, text: string, where: string): void {
    if (spec.type === "list" || spec.type === "image") {
      this.out.error("bad-default", where, `A ${spec.type} cannot have a default.`, "Remove default, and use if in the scene when it is optional.");
      return;
    }
    // Read like a value someone passes, so a default obeys the prop's own limits.
    const value = readProps([{ ...spec, required: false }], { [spec.name]: text }, `${where} default`, this.out)[spec.name];
    if (value !== undefined) spec.default = value;
  }

  private description(el: Element): string {
    const text = el.childNodes.map((n) => (n.nodeName === "#text" ? (n as DefaultTreeAdapterTypes.TextNode).value : " ")).join("");
    for (const node of el.childNodes) {
      if ("tagName" in node && node.tagName !== "prop") this.out.error("element-not-allowed", this.line(node), `<${node.tagName}> cannot stand in a prop description.`, "Write plain text.");
    }
    const description = text.replace(/\s+/g, " ").trim();
    if (countCharacters(description, 400) > 400) this.out.error("description-too-long", this.line(el), "The description is longer than 400 characters.", "Say it in one sentence.");
    return description;
  }

  private style(el: Element | undefined): CssFacts {
    if (!el) return checkCss("", "stylesheet", this.place, this.out);
    this.attributes(el, []);
    const text = el.childNodes[0] as DefaultTreeAdapterTypes.TextNode | undefined;
    const first = text?.sourceCodeLocation?.startLine ?? 1;
    return checkCss(text?.value ?? "", "stylesheet", (line) => this.place(first + line - 1), this.out);
  }

  private example(el: Element): Template["example"] | undefined {
    const where = this.line(el);
    const seconds = this.attributes(el, ["duration"]).get("duration") ?? "3";
    const duration = Number(seconds.replace(/s$/, ""));
    if (!(duration > 0 && duration <= 60)) this.out.error("bad-time", where, `duration="${seconds.slice(0, 40)}" is not a length in seconds.`, 'Write duration="3".');
    const location = el.sourceCodeLocation;
    // The raw text, not the parsed one: JSON may contain < and & that HTML would read as markup.
    const json = this.source.slice(location?.startTag?.endOffset ?? 0, location?.endTag?.startOffset ?? 0);
    let data: { props?: unknown; at?: unknown };
    try {
      data = JSON.parse(json) as typeof data;
    } catch (error) {
      this.out.error("bad-example", where, `The example is not valid JSON: ${(error as Error).message}`, 'Write { "props": { ... }, "at": { "value": 0.6 } }.');
      return undefined;
    }
    const { props, at, ...rest } = data ?? {};
    if (typeof props !== "object" || props === null || (at !== undefined && (typeof at !== "object" || at === null)) || Object.keys(rest).length) {
      this.out.error("bad-example", where, 'The example needs "props" and may have "at", nothing else.', 'Write { "props": { ... }, "at": { "value": 0.6 } }.');
      return undefined;
    }
    return { props: props as Record<string, unknown>, ...(at !== undefined && { at: at as Record<string, number> }), duration };
  }

  private attributes(el: Element, known: string[]): Map<string, string> {
    for (const { name } of el.attrs) {
      if (!known.includes(name)) this.out.error("attribute-not-allowed", this.line(el), `<${el.tagName}> has no attribute "${name.slice(0, 60)}".`, suggest(name, known));
    }
    return new Map(el.attrs.map((a) => [a.name, a.value]));
  }

  /** HTML closes forgotten tags silently and in surprising places, so every tag must be closed by its author. */
  private closed(root: Element, deep = true): void {
    const stack = [root];
    for (let el = stack.pop(); el; el = stack.pop()) {
      const location = el.sourceCodeLocation;
      const openingTag = this.source.slice(location?.startOffset, location?.startTag?.endOffset ?? location?.endOffset);
      const selfClosed = VOID.has(el.tagName) || (el.namespaceURI === SVG && openingTag.endsWith("/>"));
      // An element that is not allowed gets its own problem; asking to close it first would mislead.
      if (el !== root && elementFix(el.tagName, el.namespaceURI)) continue;
      if (!location?.endTag && !selfClosed) {
        const name = el.tagName.slice(0, 60);
        this.out.error("unclosed-tag", this.line(el), `<${name}> is not closed, or is closed in the wrong place.`, `Write <${name}>...</${name}>; <${name} /> does not close it, and <p> cannot contain blocks such as <div>.`);
        return;
      }
      if (deep) for (const child of el.childNodes) if ("tagName" in child) stack.push(child);
    }
  }

  private line(el: Element): string {
    return this.place(el.sourceCodeLocation?.startLine ?? 1);
  }
}

/** Removes comments and the harmless xmlns that drawing programs write. */
function clean(el: Element): void {
  el.attrs = el.attrs.filter((a) => !a.name.startsWith("xmlns"));
  el.childNodes = el.childNodes.filter((n) => n.nodeName !== "#comment");
  for (const child of el.childNodes) if ("tagName" in child) clean(child);
}

/** Line endings differ between checkouts and must not change the hash. */
const hashSource = (source: string): string => createHash("sha256").update(source.replaceAll("\r\n", "\n")).digest("hex");
