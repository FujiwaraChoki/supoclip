import type { Element, ElementContent, Root, RootContent } from "hast";
import rehypeParse from "rehype-parse";
import rehypeRemark from "rehype-remark";
import remarkGfm from "remark-gfm";
import remarkStringify from "remark-stringify";
import { unified } from "unified";

/** Page chrome and media: nothing a reader of the text needs. */
const DROPPED = new Set([
  "audio", "button", "canvas", "dialog", "footer", "form", "iframe", "img", "input", "nav",
  "noscript", "picture", "script", "select", "style", "svg", "template", "textarea", "video",
]);

type Parent = Root | Element;

const isElement = (node: RootContent | ElementContent): node is Element => node.type === "element";

function find(node: Parent, test: (element: Element) => boolean): Element | undefined {
  for (const child of node.children) {
    if (!isElement(child)) continue;
    if (test(child)) return child;
    const nested = find(child, test);
    if (nested) return nested;
  }
}

function textOf(node: Parent): string {
  return node.children
    .map((child) => (child.type === "text" ? child.value : isElement(child) ? textOf(child) : ""))
    .join("")
    .replace(/\s+/g, " ")
    .trim();
}

function isDropped(element: Element): boolean {
  if (DROPPED.has(element.tagName)) return true;
  // The site header, not an article's own <header> with its title.
  if (element.tagName === "header" && !find(element, (child) => child.tagName === "h1")) return true;
  const { ariaHidden, hidden } = element.properties;
  return ariaHidden === "true" || hidden === true;
}

const contains = (node: Parent, tagName: string) => Boolean(find(node, (element) => element.tagName === tagName));

/** The page's `<main>`. The landing page has none of its own, only one inside its picture of the app. */
function findContent(tree: Root): Element | undefined {
  const main = find(tree, (node) => node.tagName === "main");
  const body = find(tree, (node) => node.tagName === "body");
  const firstHeading = find(tree, (node) => node.tagName === "h1");
  if (!main || !body || !firstHeading || find(main, (node) => node === firstHeading)) return main;
  dropAll(body, "main");
  return body;
}

function dropAll(node: Parent, tagName: string) {
  node.children = node.children.filter((child) => !isElement(child) || child.tagName !== tagName) as typeof node.children;
  for (const child of node.children) if (isElement(child)) dropAll(child, tagName);
}

/** A card that is one big link: its heading becomes the link and its text follows. */
function flattenCard(card: Element): Element {
  const heading = find(card, (node) => /^h[2-4]$/.test(node.tagName))!;
  const text = find(card, (node) => node.tagName === "p" && textOf(node).length > 40);
  const link: Element = { type: "element", tagName: "a", properties: { href: card.properties.href }, children: [{ type: "text", value: textOf(heading) }] };
  return paragraph(text ? [link, { type: "text", value: `: ${textOf(text)}` }] : [link]);
}

const INLINE = new Set(["a", "span", "time", "strong", "em", "code"]);

const paragraph = (children: ElementContent[]): Element => ({ type: "element", tagName: "p", properties: {}, children });

function clean(node: Parent, pageUrl: string) {
  const children: Array<RootContent | ElementContent> = [];
  const page = pageUrl.replace(/\/$/, "");
  for (const child of node.children) {
    if (!isElement(child)) {
      if (child.type === "text") children.push(child);
      continue;
    }
    if (isDropped(child)) continue;
    if (child.tagName === "a" && typeof child.properties.href === "string") {
      const href = new URL(child.properties.href, pageUrl).toString();
      // Table of contents: jumps within this page.
      if (href.replace(/\/?#.*$/, "") === page && href.includes("#")) continue;
      child.properties.href = href;
      if (["h2", "h3", "h4"].some((tag) => contains(child, tag))) {
        children.push(flattenCard(child));
        continue;
      }
    }
    // Neighbours that only CSS spaces apart would otherwise run together.
    const previous = children.at(-1);
    if (previous && isElement(previous) && INLINE.has(previous.tagName) && INLINE.has(child.tagName)) {
      children.push({ type: "text", value: previous.tagName === "a" && child.tagName === "a" ? " · " : " " });
    }
    // FAQ questions live in <summary>; keep them as headings.
    if (child.tagName === "summary") child.tagName = "h3";
    // Headings are one line in Markdown.
    if (/^h[1-6]$/.test(child.tagName)) {
      child.children = child.children.map((item) => (isElement(item) && item.tagName === "br" ? { type: "text", value: " " } : item));
    }
    if (child.tagName === "table") {
      const caption = child.children.find((item): item is Element => isElement(item) && item.tagName === "caption");
      if (caption) {
        child.children = child.children.filter((item) => item !== caption);
        children.push(paragraph([{ type: "text", value: textOf(caption) }]));
      }
    }
    clean(child, pageUrl);
    children.push(child);
  }
  node.children = children as typeof node.children;
}

export interface MarkdownPage {
  title: string;
  description: string;
  /** ISO timestamp from the page's own metadata, when it has one. */
  updated?: string;
  body: string;
}

/** The readable part of one of our pages as GitHub-flavored Markdown. */
export function htmlToMarkdown(html: string, pageUrl: string): MarkdownPage {
  const tree = unified().use(rehypeParse).parse(html);
  const meta = (key: "name" | "property", value: string) => {
    const content = find(tree, (node) => node.tagName === "meta" && node.properties[key] === value)?.properties.content;
    return typeof content === "string" ? content : undefined;
  };
  const title = find(tree, (node) => node.tagName === "title");
  const content = findContent(tree);
  if (!content) throw new Error(`No <main> on ${pageUrl}`);
  clean(content, pageUrl);

  const processor = unified().use(rehypeRemark).use(remarkGfm).use(remarkStringify, { bullet: "-", rule: "-" });
  const markdown = processor.stringify(processor.runSync({ type: "root", children: [content] } satisfies Root) as never);

  return {
    title: title ? textOf(title) : "SupoClip",
    description: meta("name", "description") ?? "",
    updated: meta("property", "article:modified_time"),
    body: String(markdown).trim(),
  };
}
