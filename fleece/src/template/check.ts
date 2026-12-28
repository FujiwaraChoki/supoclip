/**
 * Checks the <scene> of a template once, when it is loaded. Everything that could go wrong for some props is an error
 * here, so filling in a template that passed cannot fail later on.
 */
import type { DefaultTreeAdapterTypes } from "parse5";
import type { PropSpec } from "../types.ts";
import { type AttributeKind, attributeFix, attributeKind, elementFix, isFilterPrimitive, placeholderTypes } from "./allowed.ts";
import { type CssFacts, checkCss } from "./css.ts";
import { LIMITS } from "./limits.ts";
import { CLASSES, EASES, IN_MS, LOOP_MS, OUT_MS, SOUNDS, STAGGER_MS, THEME_VARS } from "./presets.ts";
import { nearest, suggest } from "../nearest.ts";
import type { Report } from "./report.ts";
import { type Scope, fill, hasStrayBraces, parseCondition, placeholders, resolveRef } from "./scope.ts";
import { parseDuration, parseTime } from "./time.ts";

type Element = DefaultTreeAdapterTypes.Element;
type Node = DefaultTreeAdapterTypes.ChildNode;

export interface CheckContext {
  props: PropSpec[];
  css: CssFacts;
  place: (line: number) => string;
  out: Report;
}

interface Surroundings {
  scope: Scope;
  /** Props that are known to be there, because an `if` around this place asked for them. */
  present: ReadonlySet<string>;
  top: boolean;
  insideId: boolean;
}

export function checkScene(scene: Element, context: CheckContext): void {
  if (!withinLimits(scene, context)) return;
  new SceneCheck(context).run(scene);
}

/** Not recursive, so that a file of 20,000 open tags is refused instead of overflowing the stack. */
function withinLimits(root: Element, { out, place }: CheckContext): boolean {
  const stack: { node: Node; depth: number }[] = root.childNodes.map((node) => ({ node, depth: 1 }));
  let count = 0;
  for (let next = stack.pop(); next; next = stack.pop()) {
    if (!("tagName" in next.node)) continue;
    const line = next.node.sourceCodeLocation?.startLine ?? 1;
    if (++count > LIMITS.elements || next.depth > LIMITS.depth) {
      const what = count > LIMITS.elements ? `more than ${LIMITS.elements} elements` : `elements nested deeper than ${LIMITS.depth}`;
      out.error("template-too-big", place(line), `The scene has ${what}.`, "Simplify it: use each for repeated parts and CSS for decoration.");
      return false;
    }
    for (const node of next.node.childNodes) stack.push({ node, depth: next.depth + 1 });
  }
  return true;
}

class SceneCheck {
  readonly c: CheckContext;
  readonly out: Report;
  readonly sets: Set<string>;
  readonly reads: { name: string; where: string }[];

  constructor(context: CheckContext) {
    this.c = context;
    this.out = context.out;
    this.sets = new Set([...THEME_VARS, ...context.css.sets]);
    this.reads = context.css.reads.map(({ name, line }) => ({ name, where: context.place(line) }));
  }

  run(scene: Element): void {
    const scope: Scope = { props: this.c.props, values: {}, loops: [] };
    this.children(scene, { scope, present: new Set(), top: true, insideId: false });
    for (const { name, where } of this.reads) {
      if (this.sets.has(name)) continue;
      this.out.warn("unknown-variable", where, `var(${name}) is never set.`, `${suggest(name, this.sets)} Or give it a fallback: var(${name}, 0).`);
    }
  }

  private children(parent: Element, around: Surroundings): void {
    for (const node of parent.childNodes) {
      if ("tagName" in node) this.element(node, around);
      else if (node.nodeName === "#text") this.text((node as DefaultTreeAdapterTypes.TextNode).value, this.c.place(node.sourceCodeLocation?.startLine ?? 1), around);
    }
  }

  private element(el: Element, around: Surroundings): void {
    const where = this.c.place(el.sourceCodeLocation?.startLine ?? 1);
    const fix = elementFix(el.tagName, el.namespaceURI);
    if (fix) {
      this.out.error("element-not-allowed", where, `<${el.tagName.slice(0, 60)}> is not allowed in a template.`, fix);
      return;
    }
    const attributes = new Map(el.attrs.map((a) => [a.prefix ? `${a.prefix}:${a.name}` : a.name, a.value]));
    const inner = this.enter(el, attributes, around, where);
    if (el.tagName === "use" && inner.insideId) {
      this.out.error("use-in-id", where, "<use> inside an element with an id can multiply without end.", "Remove the id, or copy the shape instead of using <use>.");
    }
    for (const [name, value] of attributes) {
      if (name === "each" || name === "if") continue;
      this.attribute(el, name, value, inner);
    }
    if (!isFilterPrimitive(el.tagName)) this.combinations(el, attributes, where);
    if (el.tagName === "img" && !attributes.has("src")) {
      this.out.error("missing-src", where, "<img> has no src.", 'Add src="{{photo}}" with an image prop.');
    }
    if (around.top) this.rootBlend(el, attributes, where);
    this.children(el, { ...inner, top: false });
  }

  /** Applies `each` and `if`: what is known inside this element, including in its own attributes. */
  private enter(el: Element, attributes: Map<string, string>, around: Surroundings, where: string): Surroundings {
    let { scope } = around;
    const present = new Set(around.present);
    const each = attributes.get("each");
    if (each !== undefined) {
      const ref = resolveRef(each.trim(), scope);
      if ("problem" in ref) this.out.error("unknown-prop", this.at(el, "each"), `each: ${ref.problem}`, ref.fix);
      else if (!("spec" in ref) || ref.spec.type !== "list") this.out.error("each-needs-list", this.at(el, "each"), `each="${each}" is not a list.`, 'Use a prop with type="list".');
      else {
        scope = { ...scope, loops: [...scope.loops, { list: ref.spec, path: each.trim(), index: 0, count: 1, entry: {} }] };
        for (const name of present) if (name.startsWith("item.")) present.delete(name);
      }
    }
    const condition = attributes.get("if");
    if (condition !== undefined) {
      const known = this.condition(condition, scope, this.at(el, "if"));
      if (known) present.add(known);
    }
    return { scope, present, top: around.top, insideId: around.insideId || attributes.has("id") };
  }

  /** Returns the prop that must be present when the condition holds. */
  private condition(text: string, scope: Scope, where: string): string | undefined {
    const condition = parseCondition(text);
    if (!condition) {
      this.out.error("bad-condition", where, `"${text.slice(0, 80)}" is not a condition.`, `Write "label", "!label", "winner == index" or "side != 'left'". For more, nest elements with their own if.`);
      return undefined;
    }
    const left = resolveRef(condition.path, scope);
    if ("problem" in left) {
      this.out.error("unknown-prop", where, left.problem, left.fix);
      return undefined;
    }
    const right = condition.compare?.right;
    if (right && "path" in right) {
      const other = resolveRef(right.path, scope);
      if ("problem" in other) this.out.error("unknown-prop", where, other.problem, `${other.fix} For a fixed text, quote it: '${right.path}'.`);
    } else if (right && "spec" in left && left.spec.type === "choice" && !left.spec.choices?.includes(String(right.literal))) {
      this.out.error("bad-choice", where, `${left.spec.name} is never "${right.literal}".`, suggest(String(right.literal), left.spec.choices ?? []));
    }
    const proves = condition.compare ? condition.compare.equal : !condition.negated;
    return proves ? condition.path : undefined;
  }

  private text(value: string, where: string, around: Surroundings): void {
    this.placeholders(value, "text", "", where, around);
  }

  /** Checks every {{name}} and returns the text with typical values, for the checks that come after. */
  private placeholders(value: string, kind: AttributeKind | "text", name: string, where: string, around: Surroundings): string | undefined {
    if (hasStrayBraces(value)) {
      this.out.error("bad-placeholder", where, `"{{" without a complete {{name}}.`, "Write {{name}} with nothing but a prop name between the braces.");
      return undefined;
    }
    const allowed = placeholderTypes(kind, name);
    const place = kind === "text" ? "text" : `${name}="..."`;
    let ok = true;
    for (const path of placeholders(value)) {
      const ref = resolveRef(path, around.scope);
      if ("problem" in ref) {
        ok = false;
        this.out.error("unknown-prop", where, ref.problem, ref.fix);
        continue;
      }
      const type = "spec" in ref ? ref.spec.type : "number";
      if (!allowed.includes(type)) {
        ok = false;
        this.out.error("placeholder-type", where, `{{${path}}} is of type ${type} and cannot be used in ${place}.`, allowed.length ? `Only ${allowed.join(", ")} props work here.${type === "text" ? " To style by a value, use a choice prop or class-<name>=\"...\"." : ""}` : "Write a fixed value here.");
      } else if (kind !== "text" && kind !== "alt" && "spec" in ref && !ref.spec.required && ref.spec.default === undefined && !around.present.has(path)) {
        ok = false;
        this.out.error("maybe-missing", where, `{{${path}}} may be missing, which would break ${place}.`, `Add if="${path}" to this element, or give the prop a default.`);
      }
    }
    if (!ok) return undefined;
    return fill(value, (path) => {
      const ref = resolveRef(path, around.scope);
      if (!("spec" in ref)) return "1";
      return ref.spec.type === "color" ? "#000000" : ref.spec.type === "choice" ? (ref.spec.choices?.[0] ?? "") : "1";
    });
  }

  private attribute(el: Element, name: string, value: string, around: Surroundings): void {
    const where = this.at(el, name);
    const kind = attributeKind(name, el.tagName, el.namespaceURI);
    if (!kind) {
      this.out.error("attribute-not-allowed", where, `${name.slice(0, 60)} is not allowed on <${el.tagName}>.`, attributeFix(name, el.tagName, el.namespaceURI));
      return;
    }
    if (kind === "class-if") {
      this.condition(value, around.scope, where);
      return;
    }
    const sample = this.placeholders(value, kind, name, where, around);
    if (sample === undefined) return;
    // Each use draws the whole mask again, so masks inside masks would take twice as long with every level.
    if (/^(mask|clip-path|filter)$/.test(name) && around.insideId && value.includes("url(")) {
      this.out.error("reference-in-id", where, `${name}="url(...)" inside an element with an id can multiply without end.`, `Put ${name} on an element that is not inside one with an id.`);
      return;
    }
    switch (kind) {
      case "engine": return this.engine(el, name, sample, around.scope, where);
      case "style": return this.style(sample, where);
      case "paint": checkCss(sample, "value", () => where, this.out).reads.forEach((r) => this.reads.push({ name: r.name, where })); return;
      case "src":
        if (!/^\s*\{\{[^{}]+\}\}\s*$/.test(value)) this.out.error("external-url", where, `src="${value.slice(0, 60)}" is not allowed; templates load nothing.`, 'Declare <prop name="photo" type="image"> and write src="{{photo}}".');
        return;
      case "href":
        if (!/^#[\w-]+$/.test(sample)) this.out.error("external-url", where, `href="${value.slice(0, 60)}" is not allowed; templates load nothing.`, 'Point to an element of this template: href="#id".');
        return;
      case "plain":
        if (name === "class") this.classes(value, where);
    }
  }

  private style(sample: string, where: string): void {
    const facts = checkCss(sample, "declarationList", () => where, this.out);
    for (const name of facts.sets) this.sets.add(name);
    for (const read of facts.reads) this.reads.push({ name: read.name, where });
  }

  private classes(value: string, where: string): void {
    const known = new Set<string>([...CLASSES, ...this.c.css.classes]);
    for (const name of fill(value, () => "{}").split(/\s+/)) {
      if (!name || name.includes("{}") || known.has(name)) continue;
      const match = nearest(name, known);
      this.out.warn("unknown-class", where, `No CSS rule uses the class "${name}".`, match ? `Use "${match}", or add .${name} to <style>.` : `Add .${name} to <style>, or remove it.`);
    }
  }

  private engine(el: Element, name: string, value: string, scope: Scope, where: string): void {
    const oneOf = (names: readonly string[], what: string): void => {
      if (!names.includes(value.trim())) this.out.error(`unknown-${what}`, where, `There is no ${what} "${value.slice(0, 60)}".`, suggest(value.trim(), names));
    };
    const isSvg = el.tagName !== "svg" && el.namespaceURI.endsWith("svg");
    switch (name) {
      case "in":
        oneOf([...Object.keys(IN_MS), ...this.c.css.keyframes], "entrance");
        if (value.trim() === "draw" && !isSvg) this.out.error("draw-needs-svg", where, 'in="draw" traces the outline of an SVG shape.', 'Put it on a <path>, <line>, <circle> or other shape, or use in="wipe".');
        return;
      case "out": return oneOf(Object.keys(OUT_MS), "exit");
      case "loop": return oneOf(Object.keys(LOOP_MS), "loop");
      case "ease": return oneOf(EASES, "ease");
      case "sfx": return oneOf(SOUNDS, "sound");
      case "split":
        if (isSvg) this.out.error("html-only", where, "split does not work inside an <svg>.", "Use a <div> or <span> for this text.");
        return oneOf(Object.keys(STAGGER_MS), "split");
      case "at": case "until": case "on": case "off": return this.time(value, scope, where);
      case "dur": case "stagger":
        if (parseDuration(value) === undefined) this.out.error("bad-time", where, `${name}="${value.slice(0, 60)}" is not a length of time.`, `Write it as ${name}="0.4s" or ${name}="250ms".`);
        return;
      case "fit":
        if (isSvg) this.out.error("html-only", where, "fit does not work inside an <svg>.", "Use a <div> or <span> for this text.");
        if (!/^([1-9]|1\d|)$/.test(value.trim())) this.out.error("bad-fit", where, `fit="${value.slice(0, 60)}" is not a number of lines.`, 'Write fit for one line, or fit="2" for up to two.');
        return;
      case "count":
        if (isSvg) this.out.error("html-only", where, "count does not work inside an <svg>.", "Use a <div> or <span> for this text.");
        if (value !== "") this.out.error("bad-count", where, "count takes no value; it counts up to the number in the text.", 'Write count, and count-from="..." for the first number.');
        return;
      case "count-from": case "sfx-volume": {
        const number = parseNumber(value);
        if (number === undefined) this.out.error("bad-number", where, `${name}="${value.slice(0, 60)}" is not a number.`, `Write it as ${name}="${name === "sfx-volume" ? "0.6" : "0"}".`);
        else if (name === "sfx-volume" && (number < 0 || number > 2)) this.out.error("bad-number", where, `sfx-volume="${value}" is out of range.`, "Use 0 to 2; 1 is normal.");
        return;
      }
      case "tween": {
        const tween = parseTween(value);
        if (tween) this.sets.add(tween.name);
        else this.out.error("bad-tween", where, `tween="${value.slice(0, 80)}" is not understood.`, 'Write a CSS variable, a start and an end: tween="--p 0 {{share}}".');
        return;
      }
      case "data-allow":
        if (value.trim() !== "overlap") this.out.error("attribute-not-allowed", where, `data-allow="${value.slice(0, 60)}" means nothing.`, 'Write data-allow="overlap".');
    }
  }

  private time(value: string, scope: Scope, where: string): void {
    const time = parseTime(value);
    if (!time) {
      const bare = /^\s*\d*\.?\d+\s*$/.test(value);
      this.out.error("bad-time", where, `"${value.slice(0, 60)}" is not a time.`, bare ? `Add the unit: "${value.trim()}s".` : 'Write "0.4s", "250ms", "@name" or "@name +0.3s".');
      return;
    }
    const { name } = time;
    if (name === undefined || name === "start" || name === "end") return;
    if (name === "item" || name === "next") {
      const loop = scope.loops.at(-1);
      if (!loop) this.out.error("unknown-time", where, `@${name} only exists inside each.`, "Use the name of a landing prop, @start or @end.");
      else if (!loop.list.lands) this.out.error("unknown-time", where, `@${name} needs landing times, and ${loop.list.name} has none.`, `Add lands to <prop name="${loop.list.name}">.`);
      return;
    }
    const [prop, index, ...rest] = name.split(".") as [string, string?, ...string[]];
    const spec = scope.props.find((p) => p.name === prop);
    const landing = scope.props.filter((p) => p.lands).map((p) => `@${p.name}`);
    if (!spec) this.out.error("unknown-time", where, `There is no time called @${name}.`, suggest(`@${prop}`, [...landing, "@start", "@end"]));
    else if (!spec.lands) this.out.error("unknown-time", where, `${prop} has no landing time.`, `Add lands to <prop name="${prop}">.`);
    else if (index !== undefined && (spec.type !== "list" || rest.length > 0 || !/^\d{1,3}$/.test(index) || Number(index) >= (spec.max ?? LIMITS.defaultList))) {
      this.out.error("unknown-time", where, `There is no time called @${name}.`, spec.type === "list" ? `Use @${prop}.0 to @${prop}.${(spec.max ?? LIMITS.defaultList) - 1}, or @item inside each.` : `Use @${prop}.`);
    }
  }

  /** Attributes that do nothing without another one are almost always a misunderstanding. */
  private combinations(el: Element, attributes: Map<string, string>, where: string): void {
    const has = (name: string): boolean => attributes.has(name);
    const needs = (name: string, others: string[], fix: string): void => {
      if (has(name) && !others.some(has)) this.out.error("no-effect", this.at(el, name), `${name} does nothing here without ${others.join(" or ")}.`, fix);
    };
    needs("at", ["in", "count", "tween", "sfx", "loop"], 'Add in="fade" (or another entrance), or remove at.');
    needs("dur", ["in", "count", "tween"], "Add an entrance with in, or remove dur.");
    needs("split", ["in"], 'Add an entrance, for example in="rise".');
    needs("stagger", ["split"], 'Add split="words" or split="letters". To delay list entries use at="@item".');
    needs("off", ["on"], "Add on, or remove off.");
    needs("ease", ["tween"], "Remove ease; it only shapes tween.");
    needs("count-from", ["count"], "Add count.");
    needs("sfx-volume", ["sfx"], "Add sfx.");
    if (has("on") && !this.c.css.classes.has("on")) {
      this.out.warn("on-without-rule", where, "The class .on is switched here, but no CSS rule uses it.", "Add a rule such as .step.on { opacity: 1 } to <style>.");
    }
  }

  /** Chrome draws the overlay on nothing, so blending with the footage cannot work. */
  private rootBlend(el: Element, attributes: Map<string, string>, where: string): void {
    const classes = (attributes.get("class") ?? "").split(/\s+/);
    const rule = this.c.css.blends.find((b) =>
      (b.type === undefined || b.type === el.tagName) && (b.id === undefined || b.id === attributes.get("id")) && b.classes.every((c) => classes.includes(c)));
    const inline = /mix-blend-mode/i.test(attributes.get("style") ?? "");
    if (!rule && !inline) return;
    this.out.error("root-blend", rule ? this.c.place(rule.line) : where, `mix-blend-mode on the outermost <${el.tagName}> has nothing to blend with.`, "Remove it, or use it on an element inside another one.");
  }

  private at(el: Element, attribute: string): string {
    const location = el.sourceCodeLocation;
    return this.c.place(location?.attrs?.[attribute.toLowerCase()]?.startLine ?? location?.startLine ?? 1);
  }
}

export function parseNumber(text: string): number | undefined {
  return /^\s*-?(\d+(\.\d+)?|\.\d+)\s*$/.test(text) ? Number(text) : undefined;
}

export function parseTween(text: string): { name: string; from: number; to: number } | undefined {
  const [name, from, to, ...rest] = text.trim().split(/\s+/) as [string, string?, string?, ...string[]];
  if (!/^--[a-z][a-z0-9-]*$/i.test(name) || from === undefined || to === undefined || rest.length) return undefined;
  const a = parseNumber(from);
  const b = parseNumber(to);
  return a === undefined || b === undefined ? undefined : { name, from: a, to: b };
}
