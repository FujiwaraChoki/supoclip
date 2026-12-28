/**
 * The CSS gate. Everything is an allowlist except properties, where the few dangerous or time-dependent ones are named.
 * What reaches the browser is generated again from the checked tree, so the browser never sees text we did not understand.
 */
import * as csstree from "css-tree";
import type { CssNode, Raw, Rule, Selector } from "css-tree";
import { IN_MS } from "./presets.ts";
import { nearest, suggest } from "../nearest.ts";
import type { Report } from "./report.ts";

/** Missing from @types/css-tree, which is a version behind. */
const { tokenize, tokenNames } = csstree as unknown as {
  tokenize(source: string, each: (type: number, start: number, end: number) => void): void;
  tokenNames: string[];
};

const AT_RULES = new Set(["keyframes", "container", "supports"]);

const FUNCTIONS = new Set([
  "var", "calc", "min", "max", "clamp", "abs", "sign", "round", "mod", "rem", "pow", "sqrt", "hypot", "log", "exp",
  "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
  "rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color", "color-mix",
  "linear-gradient", "radial-gradient", "conic-gradient",
  "repeating-linear-gradient", "repeating-radial-gradient", "repeating-conic-gradient",
  "translate", "translatex", "translatey", "translatez", "translate3d", "scale", "scalex", "scaley", "scalez", "scale3d",
  "rotate", "rotatex", "rotatey", "rotatez", "rotate3d", "skew", "skewx", "skewy", "matrix", "matrix3d", "perspective",
  "blur", "brightness", "contrast", "drop-shadow", "grayscale", "hue-rotate", "invert", "opacity", "saturate", "sepia",
  "cubic-bezier", "steps", "linear",
  "circle", "ellipse", "inset", "polygon", "path", "xywh", "rect", "shape",
  "minmax", "repeat", "fit-content", "counter", "counters",
]);

const PSEUDO_CLASSES = new Set([
  "dir", "first-child", "last-child", "only-child", "nth-child", "nth-last-child", "first-of-type", "last-of-type",
  "only-of-type", "nth-of-type", "nth-last-of-type", "not", "is", "where", "has", "empty", "host",
]);
const PSEUDO_ELEMENTS = new Set(["before", "after", "first-letter", "first-line", "marker"]);

const VENDOR = new Set([
  "-webkit-text-stroke", "-webkit-text-stroke-width", "-webkit-text-stroke-color", "-webkit-text-fill-color",
  "-webkit-background-clip", "-webkit-line-clamp", "-webkit-box-orient", "-webkit-mask", "-webkit-mask-image",
  "-webkit-mask-size", "-webkit-mask-position", "-webkit-mask-repeat", "-webkit-mask-composite",
]);

const BANNED: [pattern: RegExp, why: string, fix: string][] = [
  [/^transition/, "Transitions run on the clock, so frames would not repeat.", 'Remove it and use the in, on, tween or loop attributes, or a @keyframes animation.'],
  [/^(-webkit-)?backdrop-filter$/, "There is nothing behind the overlay to blur.", "Remove it and use a solid or translucent background."],
  [/^(animation-(timeline|range|trigger)|scroll-timeline|view-timeline|timeline-|trigger-|view-transition)/, "Animations may only depend on the scene's time.", "Remove it."],
  [/^behavior$/, "This property loads code.", "Remove it."],
];

/** On :host only what arranges the content; the box itself belongs to the engine. */
const HOST_PROPERTIES = /^(--|align-(items|content)$|justify-(items|content)$|place-|gap$|row-gap$|column-gap$|padding|flex-direction$|text-|line-height$|letter-spacing$|word-spacing$|font|color$)/;

const POSITIONS = new Set(["static", "relative", "absolute"]);

export interface CssFacts {
  /** Generated from the checked tree. */
  text: string;
  classes: Set<string>;
  keyframes: Set<string>;
  /** Custom properties that are set somewhere. */
  sets: Set<string>;
  /** Custom properties that are read without a fallback. */
  reads: { name: string; line: number }[];
  /** Rules that set mix-blend-mode, by what their last part matches. */
  blends: { line: number; type?: string; classes: string[]; id?: string }[];
}

type Context = "stylesheet" | "declarationList" | "value";
type Place = (line: number) => string;

/** Checks CSS and reports into `out`. `place` turns a line of the source (from 1) into a `where`. */
export function checkCss(source: string, context: Context, place: Place, out: Report): CssFacts {
  const facts: CssFacts = { text: "", classes: new Set(), keyframes: new Set(), sets: new Set(), reads: [], blends: [] };
  if (!checkTokens(source, place, out)) return facts;

  let broken = false;
  const tree = csstree.parse(source, {
    context,
    positions: true,
    parseCustomProperty: true,
    onParseError(error) {
      broken = true;
      out.error("bad-css", place((error as { line?: number }).line ?? 1), `The CSS cannot be read: ${error.message}.`, "Fix the syntax here. Each declaration needs `name: value;`, and nested rules start with `&`.");
    },
  });
  if (broken) return facts;

  new Inspector(place, out, facts).run(tree);
  // A string may hold an escaped "</style>", which the generator writes out plainly. "<\/" means the same in CSS.
  if (!out.failed) facts.text = csstree.generate(tree).replaceAll("</", "<\\/");
  return facts;
}

/** Things that would let the text mean something else to the browser than to our parser. */
function checkTokens(source: string, place: Place, out: Report): boolean {
  let ok = true;
  let depth = 0;
  const fail = (offset: number, code: string, message: string, fix: string): void => {
    ok = false;
    out.error(code, place(source.slice(0, offset).split("\n").length), message, fix);
  };
  tokenize(source, (type, start, end) => {
    if (!ok) return;
    const name = tokenNames[type]!;
    if (name === "{-token") depth++;
    else if (name === "}-token" && --depth < 0) fail(start, "bad-css", "There is a } without a {.", "Remove the extra }.");
    else if (name === "CDO-token" || name === "CDC-token") fail(start, "bad-css", "HTML comments do not work inside CSS.", "Use /* ... */.");
    else if (name === "bad-string-token" || name === "bad-url-token") fail(start, "bad-css", "This string or url() is not closed.", "Close the quote or the parenthesis.");
    else if (name !== "string-token" && name !== "comment-token" && source.slice(start, end).includes("\\")) {
      fail(start, "css-escape", "Backslash escapes are only allowed inside quoted strings.", "Write the name in plain letters.");
    }
  });
  if (ok && depth > 0) fail(source.length, "bad-css", "A { is never closed.", "Add the missing }.");
  return ok;
}

type WalkContext = { rule: Rule | null; declaration: csstree.Declaration | null };

class Inspector {
  readonly place: Place;
  readonly out: Report;
  readonly facts: CssFacts;

  constructor(place: Place, out: Report, facts: CssFacts) {
    this.place = place;
    this.out = out;
    this.facts = facts;
  }

  run(tree: CssNode): void {
    const inspector = this;
    csstree.walk(tree, {
      enter(this: unknown, node: CssNode) {
        inspector.visit(node, this as WalkContext);
      },
    });
  }

  private where(node: CssNode): string {
    return this.place(node.loc?.start.line ?? 1);
  }

  private visit(node: CssNode, context: WalkContext): void {
    switch (node.type) {
      case "Atrule": return this.atrule(node);
      case "Rule": return this.rule(node);
      case "Declaration": return this.declaration(node, context.rule);
      case "Function": return this.func(node);
      case "Url": return this.url(node, context.declaration);
      case "ClassSelector": this.facts.classes.add(node.name); return;
      case "PseudoClassSelector": return this.pseudo(node, node.name, PSEUDO_CLASSES);
      case "PseudoElementSelector": return this.pseudo(node, node.name, PSEUDO_ELEMENTS);
      case "Raw": return this.raw(node);
    }
  }

  private atrule(node: csstree.Atrule): void {
    const name = node.name.toLowerCase();
    if (!AT_RULES.has(name)) {
      const fix: Record<string, string> = {
        import: "Paste the rules you need into this <style>.",
        "font-face": "Use var(--font-display) or var(--font-body); fonts come from the theme.",
        media: "Use @container with cqw and cqh; the layer is the container.",
      };
      this.out.error("css-at-rule", this.where(node), `@${node.name} is not allowed.`, fix[name] ?? "Use only @keyframes, @container or @supports.");
      return;
    }
    if (name !== "keyframes") return;
    const first = node.prelude?.type === "AtrulePrelude" ? node.prelude.children.first : null;
    if (first?.type !== "Identifier") {
      this.out.error("bad-css", this.where(node), "@keyframes needs a plain name.", "Write @keyframes my-name { ... } without quotes.");
    } else if (Object.hasOwn(IN_MS, first.name)) {
      this.out.error("keyframes-name", this.where(node), `"${first.name}" is a built-in entrance.`, `Rename the @keyframes, for example "my-${first.name}".`);
    } else {
      this.facts.keyframes.add(first.name);
    }
  }

  private rule(node: Rule): void {
    if (!isHostRule(node)) return;
    if (csstree.generate(node.prelude) !== ":host") {
      this.out.error("css-host", this.where(node), ":host must stand alone.", "Write a rule with only :host as its selector.");
    }
    if (csstree.find(node.block, (n) => n.type === "Rule")) {
      this.out.error("css-host", this.where(node), "Rules cannot be nested inside :host.", "Move the nested rule to the top level.");
    }
  }

  private declaration(node: csstree.Declaration, rule: Rule | null): void {
    const where = this.where(node);
    const name = node.property.toLowerCase();
    if (node.important) {
      this.out.error("css-important", where, "!important would switch off the engine's animations.", "Remove !important and use a more specific selector.");
    }
    if (rule && isHostRule(rule) && !HOST_PROPERTIES.test(name)) {
      this.out.error("css-host", where, `${name} cannot be set on :host; the engine places the layer.`, "Set it on an element inside the scene.");
    }
    if (name.startsWith("--")) {
      this.facts.sets.add(node.property);
      return;
    }
    const banned = BANNED.find(([pattern]) => pattern.test(name));
    if (banned) {
      this.out.error("css-property", where, `${name} is not allowed. ${banned[1]}`, banned[2]);
      return;
    }
    if (name.startsWith("-") && !VENDOR.has(name)) {
      this.out.error("css-property", where, `${name} is not allowed.`, suggest(name, VENDOR, "the standard property, or one of"));
      return;
    }
    if (name === "position") this.position(node, where);
    if (name === "mix-blend-mode" && rule) this.blend(rule);
    this.matchSyntax(node, name, where);
  }

  private position(node: csstree.Declaration, where: string): void {
    const value = csstree.generate(node.value).toLowerCase();
    if (POSITIONS.has(value)) return;
    this.out.error("css-position", where, `position: ${value} is not allowed.`, "Use position: absolute or relative.");
  }

  private matchSyntax(node: csstree.Declaration, name: string, where: string): void {
    // Past a certain length the matcher gives up noisily, and nobody mistypes a value that long.
    const { start, end } = node.loc ?? { start: { offset: 0 }, end: { offset: 0 } };
    const { error } = csstree.lexer.matchProperty(name, end.offset - start.offset > 1000 ? "initial" : node.value);
    if (!error) return;
    if (error.name === "SyntaxReferenceError") {
      const known = Object.keys((csstree.lexer as unknown as { properties: object }).properties).filter((p) => !p.startsWith("-"));
      const match = nearest(name, known);
      this.out.error("css-property", where, `There is no CSS property "${name}".`, match ? `Use "${match}".` : "Remove it.");
    } else if (error.name === "SyntaxMatchError") {
      this.out.warn("css-value", where, `The browser will probably ignore "${name}: ${csstree.generate(node.value)}".`, `Use a valid value for ${name}.`);
    }
  }

  private func(node: csstree.FunctionNode): void {
    const name = node.name.toLowerCase();
    if (!FUNCTIONS.has(name)) {
      const match = nearest(name, FUNCTIONS);
      this.out.error("css-function", this.where(node), `${node.name}() is not allowed.`, match ? `Use ${match}().` : "Use calc(), var(), a colour, a gradient, a filter or a transform function.");
      return;
    }
    const first = node.children.first;
    if (name === "var" && first?.type === "Identifier" && node.children.size === 1) {
      this.facts.reads.push({ name: first.name, line: node.loc?.start.line ?? 1 });
    }
  }

  private url(node: csstree.Url, declaration: csstree.Declaration | null): void {
    const value = node.value as unknown as string;
    if (/^#[\w-]+$/.test(value)) {
      // The checks of the scene see where an attribute stands. Through CSS a mask could sit inside another one.
      if (declaration && !/^(fill|stroke)$/i.test(declaration.property)) {
        this.out.error("css-reference", this.where(node), `${declaration.property}: url(${value}) is not allowed in CSS.`, `Write it on an SVG element as an attribute, like clip-path="url(${value})", or use a CSS shape or gradient.`);
      }
      return;
    }
    this.out.error("external-url", this.where(node), `url(${value.slice(0, 60)}) is not allowed; templates load nothing.`, "Use url(#id) of an element in this template, or an <img> with an image prop.");
  }

  private pseudo(node: CssNode, name: string, allowed: Set<string>): void {
    if (allowed.has(name.toLowerCase())) return;
    this.out.error("css-selector", this.where(node), `:${name} does nothing in a video, or is not allowed.`, "Use a class; to change it over time use on=\"...\" and .on.");
  }

  private raw(node: Raw): void {
    if (/^[;\s]*$/.test(node.value)) return;
    this.out.error("bad-css", this.where(node), `This CSS is not understood: ${node.value.trim().slice(0, 60)}`, "Rewrite it in plain, standard CSS.");
  }

  private blend(rule: Rule): void {
    if (rule.prelude.type !== "SelectorList") return;
    rule.prelude.children.forEach((selector) => {
      // What "&" stands for is the outer rule's business; guessing would accuse the wrong element.
      if (selector.type !== "Selector" || csstree.find(selector, (n) => n.type === "NestingSelector")) return;
      this.facts.blends.push({ line: rule.loc?.start.line ?? 1, ...lastCompound(selector) });
    });
  }
}

const isHostRule = (rule: Rule): boolean => /:host/i.test(csstree.generate(rule.prelude));

function lastCompound(selector: Selector): { type?: string; classes: string[]; id?: string } {
  let part: { type?: string; classes: string[]; id?: string } = { classes: [] };
  selector.children.forEach((node) => {
    if (node.type === "Combinator") part = { classes: [] };
    else if (node.type === "ClassSelector") part.classes.push(node.name);
    else if (node.type === "IdSelector") part.id = node.name;
    else if (node.type === "TypeSelector" && node.name !== "*") part.type = node.name;
  });
  return part;
}
