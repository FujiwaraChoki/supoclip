/** The HTML gate: which elements and attributes a template may use, and what a placeholder may do in each attribute. */
import type { PropType } from "../types.ts";
import { nearest } from "../nearest.ts";

export const SVG = "http://www.w3.org/2000/svg";
export const HTML = "http://www.w3.org/1999/xhtml";

const words = (text: string): Set<string> => new Set(text.trim().split(/\s+/));

const HTML_ELEMENTS = words(`
  div span p h1 h2 h3 b strong i em u s small sub sup mark br wbr img ul ol li section header footer figure figcaption svg`);

/** Left out on purpose: animate* and set (they can rewrite href), a, image, feImage, style, title and desc (HTML inside). */
const SVG_ELEMENTS = words(`
  svg g defs path rect circle ellipse line polyline polygon text tspan use symbol
  linearGradient radialGradient stop clipPath mask filter
  feGaussianBlur feOffset feMerge feMergeNode feFlood feComposite feColorMatrix feDropShadow feBlend feMorphology
  feTurbulence feDisplacementMap`);

const HTML_ATTRIBUTES = words("class style id dir lang");
const IMAGE_ATTRIBUTES = words("src alt width height");

const SVG_ATTRIBUTES = words(`
  class style id d x y x1 y1 x2 y2 cx cy r rx ry fx fy dx dy width height viewBox points transform pathLength
  preserveAspectRatio fill-opacity fill-rule stroke-width stroke-linecap stroke-linejoin stroke-dasharray
  stroke-dashoffset stroke-opacity stroke-miterlimit opacity offset stop-color stop-opacity clip-rule vector-effect
  gradientUnits gradientTransform spreadMethod clipPathUnits maskUnits maskContentUnits filterUnits primitiveUnits
  text-anchor dominant-baseline font-size font-weight letter-spacing href fill stroke clip-path mask filter`);

const FILTER_ATTRIBUTES = words(`
  in in2 result stdDeviation values type mode operator radius scale k1 k2 k3 k4 dx dy x y width height
  flood-color flood-opacity baseFrequency numOctaves seed stitchTiles xChannelSelector yChannelSelector edgeMode`);

/** SVG attributes that are read as CSS and could hold a url(). */
const PAINT_ATTRIBUTES = words("fill stroke clip-path mask filter");

/** Attributes the engine reads. Those in the first group may contain number placeholders. */
const ENGINE_NUMERIC = words("at until on off dur stagger count-from tween sfx-volume");
const ENGINE_FIXED = words("each if in out loop split ease fit count sfx data-allow");

const WHY_NOT: Record<string, string> = {
  script: "Delete it. Use in, on, count, tween and loop to animate.",
  style: "Move the rules into the one <style> at the top of the file.",
  video: "Delete it. Footage and B-roll are placed by the video file, not by a template.",
  audio: 'Delete it. Use sfx="..." on the element that makes the sound.',
  canvas: "Draw it with inline SVG.",
  animate: 'Use in="draw", tween or a CSS @keyframes animation.',
  a: "Use a <span>.",
  image: "Use an <img> with an image prop, next to the <svg>.",
  table: "Use <div> with CSS grid.",
  button: 'Use <div class="pill">.',
  link: "Delete it. Fonts come from the theme and all CSS goes into <style>.",
};

/** Undefined when the element is fine, otherwise how to fix it. */
export function elementFix(name: string, namespace: string): string | undefined {
  const allowed = namespace === SVG ? SVG_ELEMENTS : namespace === HTML ? HTML_ELEMENTS : new Set<string>();
  if (allowed.has(name)) return undefined;
  const reason = Object.hasOwn(WHY_NOT, name) ? WHY_NOT[name] : undefined;
  if (reason) return reason;
  if (namespace === HTML && [...SVG_ELEMENTS].some((e) => e.toLowerCase() === name)) return "Put it inside an <svg>.";
  const match = nearest(name, allowed);
  return match ? `Use <${match}>.` : "Use a <div> or a <span>.";
}

export const isFilterPrimitive = (name: string): boolean => name.startsWith("fe");

export type AttributeKind =
  | "engine" // read by expandTemplate and turned into data attributes
  | "class-if" // class-winner="condition"
  | "style" // a list of CSS declarations
  | "paint" // one CSS value that may contain url(#id)
  | "src"
  | "href"
  | "alt"
  | "plain";

/** What an attribute is on this element, or undefined when it is not allowed there. */
export function attributeKind(name: string, element: string, namespace: string): AttributeKind | undefined {
  const svg = namespace === SVG;
  if (svg && isFilterPrimitive(element)) return FILTER_ATTRIBUTES.has(name) ? "plain" : name === "id" ? "plain" : undefined;
  if (/^class-[a-z][a-z0-9-]*$/.test(name)) return "class-if";
  if (ENGINE_NUMERIC.has(name) || ENGINE_FIXED.has(name)) return "engine";
  if (name === "style") return "style";
  if (svg) {
    if (name === "href") return element === "use" ? "href" : undefined;
    if (PAINT_ATTRIBUTES.has(name)) return "paint";
    return SVG_ATTRIBUTES.has(name) ? "plain" : undefined;
  }
  if (element === "img" && IMAGE_ATTRIBUTES.has(name)) return name === "src" ? "src" : name === "alt" ? "alt" : "plain";
  return HTML_ATTRIBUTES.has(name) ? "plain" : undefined;
}

export function attributeFix(name: string, element: string, namespace: string): string {
  if (/^on./.test(name)) return 'Delete it; scripts never run. To change something at a moment use on="@name" and the class .on.';
  if (name.startsWith("data-")) return `Delete it; the engine writes data attributes itself.${name === "data-in" ? ' Use in="...".' : ""}`;
  if (name === "href" || name === "src" || name.endsWith(":href")) return 'Delete it. Pictures come from an image prop: <img src="{{photo}}">. Only <use> takes href="#id".';
  if (name.includes("{{")) return "Placeholders cannot be attribute names. Use class-<name>=\"condition\" or if=\"condition\".";
  const own = namespace === SVG ? (isFilterPrimitive(element) ? FILTER_ATTRIBUTES : SVG_ATTRIBUTES) : element === "img" ? [...HTML_ATTRIBUTES, ...IMAGE_ATTRIBUTES] : HTML_ATTRIBUTES;
  const match = nearest(name, [...own, ...ENGINE_NUMERIC, ...ENGINE_FIXED]);
  return match ? `Use ${match}="...".` : "Remove it, or do it in CSS with a class.";
}

/** Which props may fill a placeholder here. Free text is kept to places where it can only ever be read as text. */
export function placeholderTypes(kind: AttributeKind | "text", name = ""): PropType[] {
  switch (kind) {
    case "text": case "alt": return ["text", "number", "choice", "emoji", "color"];
    case "style": case "paint": return ["number", "color"];
    case "src": return ["image"];
    case "href": return ["number"];
    case "plain": return ["number", "choice", "color"];
    case "engine": return ENGINE_NUMERIC.has(name) ? ["number"] : [];
    case "class-if": return [];
  }
}
