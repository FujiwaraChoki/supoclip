/** Fills a template with props and times. The result is plain HTML with every time in whole milliseconds. */
import { createHash } from "node:crypto";
import { type DefaultTreeAdapterTypes, defaultTreeAdapter as dom, html as parse5Html, parseFragment, serialize } from "parse5";
import { FleeceError, type Problem } from "../errors.ts";
import { separator } from "../text/scripts.ts";
import type { ExpandedScene, SoundCue, Template } from "../types.ts";
import { attributeKind, isFilterPrimitive } from "./allowed.ts";
import { parseNumber, parseTween } from "./check.ts";
import { type Landings, computeLandings } from "./landings.ts";
import { LIMITS } from "./limits.ts";
import { COUNT_MS, IN_MS, KEYFRAMES_IN_MS, LAYER_FADE_MS, STAGGER_MS, TWEEN_MS } from "./presets.ts";
import { countCharacters, readProps } from "./props.ts";
import { Report } from "./report.ts";
import { type Loop, type Scope, type Values, fill, holds, parseCondition, valueOf } from "./scope.ts";
import { parseDuration, parseTime } from "./time.ts";

type Element = DefaultTreeAdapterTypes.Element;
type Parent = DefaultTreeAdapterTypes.ParentNode;

export interface ExpandInput {
  props: Record<string, unknown>;
  /** Seconds from the scene start, by landing name. */
  anchors: Record<string, number>;
  /** Seconds. */
  duration: number;
  /** The scene's place in the project, "scenes.chart1". */
  where: string;
  scene?: string;
  /** Turns the path in an image prop into an absolute path, or throws when it may not be used. */
  resolveAsset?: (path: string) => string;
  /** The theme's `motion`, so that `settled` matches entrances the runtime slows down or speeds up. */
  motion?: number;
}

export function expandTemplate(t: Template, input: ExpandInput): { expanded?: ExpandedScene; problems: Problem[] } {
  const out = new Report(input.scene);
  const duration = Math.round(input.duration * 1000);
  if (!(duration > 0)) {
    out.error("bad-time", input.where, "The scene has no length.", "Make it end after it starts.");
    return { problems: out.problems };
  }
  const values = readProps(t.props, input.props, `${input.where}.props`, out);
  const landings = computeLandings(t.props, values, input.anchors, duration, input.where, out);
  if (out.failed) return { problems: out.problems };

  const expansion = new Expansion(t, input, duration, landings, out);
  const html = expansion.run({ props: t.props, values, loops: [] });
  if (out.failed) return { problems: out.problems };
  const settled = Math.min(expansion.settled, Math.max(0, duration - LAYER_FADE_MS)) / 1000;
  return { expanded: { html, css: t.css, cues: expansion.cues, settled, assets: expansion.assets }, problems: out.problems };
}

class Expansion {
  readonly t: Template;
  readonly input: ExpandInput;
  readonly duration: number;
  readonly landings: Landings;
  readonly out: Report;
  readonly assets: Record<string, string> = {};
  readonly cues: SoundCue[] = [];
  settled = 0;
  private elements = 0;
  private characters = 0;

  constructor(t: Template, input: ExpandInput, duration: number, landings: Landings, out: Report) {
    this.t = t;
    this.input = input;
    this.duration = duration;
    this.landings = landings;
    this.out = out;
  }

  run(scope: Scope): string {
    const result = dom.createDocumentFragment();
    this.children(parseFragment(this.t.html), result, scope);
    this.cues.sort((a, b) => a.at - b.at);
    return this.out.failed ? "" : serialize(result);
  }

  private children(from: Parent, to: Parent, scope: Scope): void {
    for (const node of from.childNodes) {
      if (this.tooBig()) return;
      if ("tagName" in node) this.repeat(node, to, scope);
      else if (node.nodeName === "#text") {
        const text = fill((node as DefaultTreeAdapterTypes.TextNode).value, (path) => display(valueOf(path, scope)));
        this.characters += text.length;
        dom.appendChild(to, dom.createTextNode(text));
      }
    }
  }

  private repeat(source: Element, to: Parent, scope: Scope): void {
    const each = attribute(source, "each")?.trim();
    if (each === undefined) return this.element(source, to, scope);
    const outer = scope.loops.at(-1);
    const list = each.startsWith("item.") ? outer?.list.fields?.find((f) => f.name === each.slice(5)) : scope.props.find((p) => p.name === each);
    const entries = valueOf(each, scope);
    if (!list || !Array.isArray(entries)) return;
    const path = each.startsWith("item.") && outer ? `${outer.path}.${outer.index}.${each.slice(5)}` : each;
    entries.forEach((entry: Values, index) => {
      if (this.tooBig()) return;
      // Repeated inline elements, such as the words of a caption, need the space that HTML has between them.
      if (index > 0) dom.appendChild(to, dom.createTextNode(separator(String(entries[index - 1].text ?? ""), String(entry.text ?? ""))));
      const loop: Loop = { list, path, index, count: entries.length, entry };
      this.element(source, to, { ...scope, loops: [...scope.loops, loop] });
    });
  }

  private element(source: Element, to: Parent, scope: Scope): void {
    if (!truth(attribute(source, "if"), scope)) return;
    this.elements++;
    const el = dom.createElement(source.tagName, source.namespaceURI as parse5Html.NS, []);
    dom.appendChild(to, el);
    const engine = new Map<string, string>();
    const classes: string[] = [];
    for (const { name, value } of source.attrs) {
      const kind = attributeKind(name, source.tagName, source.namespaceURI);
      const filled = (): string => fill(value, (path) => display(valueOf(path, scope)));
      if (kind === "class-if") {
        if (truth(value, scope)) classes.push(name.slice(6));
      } else if (kind === "engine") {
        engine.set(name, filled());
      } else {
        el.attrs.push({ name, value: kind === "src" ? this.asset(value, scope) : filled() });
      }
    }
    if (classes.length) addClasses(el, classes);
    for (const { value } of el.attrs) this.characters += value.length;
    this.children(source, el, scope);
    if (!isFilterPrimitive(source.tagName)) this.animate(el, engine, scope);
  }

  /** Turns the engine's attributes into the numeric data attributes the runtime reads. */
  private animate(el: Element, engine: Map<string, string>, scope: Scope): void {
    if (engine.size === 0) return;
    const data = (name: string, value: string | number): void => void el.attrs.push({ name: `data-${name}`, value: String(value) });
    const has = (name: string): boolean => engine.has(name);
    const get = (name: string): string => engine.get(name)!.trim();

    const at = has("at") ? this.time(get("at"), scope) : 0;
    const dur = has("dur") ? this.length(get("dur"), "dur") : undefined;
    const out = has("out") ? get("out") : has("until") ? "fade" : undefined;
    if (at >= this.duration && has("at")) {
      this.out.warn("time-outside-scene", this.input.where, `In ${this.t.id}, something enters at ${engine.get("at")}, which is after the scene ends.`, "End the scene later, or land that part on an earlier word.");
    }

    if (["in", "count", "tween", "loop"].some(has)) data("at", at);
    if (dur !== undefined) data("dur", dur);
    if (has("in")) {
      data("in", get("in"));
      const parts = has("split") ? this.split(el, engine, data) : 0;
      this.settle(at + (dur ?? defaultEntrance(get("in")) * (this.input.motion ?? 1)) + parts);
    }
    if (has("count")) {
      if (!/\p{Nd}/u.test(textOf(el))) this.out.warn("nothing-to-count", this.input.where, `In ${this.t.id}, "${textOf(el).trim().slice(0, 40)}" has no number to count up to.`, "Write the value with digits, or use another template.");
      data("count", "");
      if (has("count-from")) data("count-from", parseNumber(get("count-from")) ?? 0);
      this.settle(at + (dur ?? COUNT_MS));
    }
    if (has("tween")) {
      const { name, from, to } = parseTween(get("tween"))!;
      data("tween", `${name} ${from} ${to}`);
      data("ease", has("ease") ? get("ease") : "out");
      this.settle(at + (dur ?? TWEEN_MS));
    }
    if (out) {
      const until = has("until") ? this.time(get("until"), scope) : this.duration;
      if (until <= at) this.out.warn("no-time-on-screen", this.input.where, `In ${this.t.id}, something would leave (${engine.get("until") ?? "@end"}) before it has entered.`, "Give the parts landing times that are further apart.");
      data("out", out);
      data("until", until);
    }
    if (has("loop")) data("loop", get("loop"));
    if (has("on")) {
      data("on", this.time(get("on"), scope));
      if (has("off")) data("off", this.time(get("off"), scope));
    }
    if (has("fit")) data("fit", get("fit") || 1);
    if (has("data-allow")) data("allow", "overlap");
    if (has("sfx") && at < this.duration) this.sound(get("sfx"), at, has("sfx-volume") ? (parseNumber(get("sfx-volume")) ?? 1) : 1);
  }

  /** Returns how much later the last part enters than the first. */
  private split(el: Element, engine: Map<string, string>, data: (name: string, value: string | number) => void): number {
    const mode = engine.get("split")!.trim() as keyof typeof STAGGER_MS;
    const stagger = engine.has("stagger") ? this.length(engine.get("stagger")!, "stagger") : STAGGER_MS[mode];
    data("split", mode);
    data("stagger", stagger);
    const text = textOf(el).trim();
    const parts = mode === "words" ? countWords(text) : countCharacters(text.replace(/\s+/g, ""));
    return stagger * Math.max(0, parts - 1);
  }

  private sound(sound: string, atMs: number, volume: number): void {
    const at = atMs / 1000;
    // Parts that land together make one sound, not a louder one.
    const same = this.cues.find((c) => c.sound === sound && c.at === at);
    if (same) same.volume = Math.max(same.volume, volume);
    else this.cues.push({ sound, at, volume });
  }

  private settle(ms: number): void {
    this.settled = Math.max(this.settled, Math.round(ms));
  }

  private time(text: string, scope: Scope): number {
    const ref = parseTime(text);
    if (!ref) return this.badTime(text);
    return Math.min(Math.max(this.named(ref.name, scope) + ref.offset, 0), this.duration);
  }

  private named(name: string | undefined, scope: Scope): number {
    if (name === undefined || name === "start") return 0;
    if (name === "end") return this.duration;
    const loop = scope.loops.at(-1);
    if (loop && name === "item") return this.landings.get(`${loop.path}.${loop.index}`)!;
    if (loop && name === "next") return this.landings.get(`${loop.path}.${loop.index + 1}`) ?? this.duration;
    // "@items.3" when only three entries were given: the moment the list is complete.
    return this.landings.get(name) ?? this.lastEntry(name.split(".")[0]!);
  }

  private lastEntry(list: string): number {
    let last = this.landings.get(list) ?? 0;
    for (let i = 0; this.landings.has(`${list}.${i}`); i++) last = this.landings.get(`${list}.${i}`)!;
    return last;
  }

  private length(text: string, name: string): number {
    return parseDuration(text) ?? this.badTime(`${name}="${text}"`);
  }

  private badTime(text: string): number {
    this.out.error("bad-time", this.input.where, `In ${this.t.id}, a prop makes the time ${text.slice(0, 60)} invalid.`, "Use a positive number for the prop that sets it.");
    return 0;
  }

  private asset(placeholder: string, scope: Scope): string {
    let url = "";
    fill(placeholder, (name) => {
      const given = String(valueOf(name, scope));
      try {
        const path = this.input.resolveAsset?.(given) ?? given;
        url = `/assets/${createHash("sha256").update(path).digest("hex").slice(0, 16)}`;
        this.assets[url] = path;
      } catch (error) {
        if (error instanceof FleeceError) for (const p of error.problems) this.out.error(p.code, p.where, p.message, p.fix);
        else this.out.error("bad-image", `${this.input.where}.props`, `The picture "${given.slice(0, 80)}" cannot be used: ${(error as Error).message}`, "Pass the path of a picture that exists.");
      }
      return "";
    });
    return url;
  }

  private tooBig(): boolean {
    if (this.elements <= LIMITS.expandedElements && this.characters <= LIMITS.expandedCharacters) return false;
    if (!this.out.failed) this.out.error("scene-too-big", this.input.where, `${this.t.id} grows to more than ${LIMITS.expandedElements} elements with these props.`, "Pass shorter lists, or use a simpler template.");
    return true;
  }
}

const attribute = (el: Element, name: string): string | undefined => el.attrs.find((a) => a.name === name)?.value;

const truth = (condition: string | undefined, scope: Scope): boolean => condition === undefined || holds(parseCondition(condition)!, scope);

const defaultEntrance = (name: string): number => (Object.hasOwn(IN_MS, name) ? IN_MS[name as keyof typeof IN_MS] : KEYFRAMES_IN_MS);

function addClasses(el: Element, classes: string[]): void {
  const existing = el.attrs.find((a) => a.name === "class");
  if (existing) existing.value = `${existing.value} ${classes.join(" ")}`.trim();
  else el.attrs.push({ name: "class", value: classes.join(" ") });
}

function textOf(node: Parent): string {
  return node.childNodes.map((n) => ("tagName" in n ? textOf(n) : n.nodeName === "#text" ? (n as DefaultTreeAdapterTypes.TextNode).value : "")).join("");
}

const wordSegmenter = new Intl.Segmenter("en", { granularity: "word" });

/** Chinese, Japanese and Thai have no spaces, so there the runtime splits by dictionary. */
function countWords(text: string): number {
  if (!/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/u.test(text)) return text.split(/\s+/).length;
  return [...wordSegmenter.segment(text)].filter((s) => s.isWordLike).length;
}

/** Numbers never use exponents, which CSS and people read differently from what was meant. */
function display(value: unknown): string {
  if (value === undefined) return "";
  return typeof value === "number" ? String(Number(value.toFixed(6))) : String(value);
}

