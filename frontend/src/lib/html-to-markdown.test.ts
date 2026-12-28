import { describe, expect, it } from "vitest";

import { htmlToMarkdown } from "./html-to-markdown";

const page = (main: string) => `<!doctype html><html><head><title>Guide | SupoClip</title>
<meta name="description" content="A guide."/><meta property="article:modified_time" content="2026-12-28"/></head>
<body><main>${main}</main></body></html>`;
const convert = (main: string) => htmlToMarkdown(page(main), "https://example.com/blog/guide");

describe("htmlToMarkdown", () => {
  it("reads the page's own metadata", () => {
    expect(convert("<h1>Guide</h1>")).toEqual({
      title: "Guide | SupoClip", description: "A guide.", updated: "2026-12-28", body: "# Guide",
    });
  });

  it("keeps tables, with the caption as text", () => {
    const { body } = convert("<table><caption>Plans</caption><thead><tr><th>Tool</th><th>Price</th></tr></thead><tbody><tr><th>A</th><td>$1</td></tr></tbody></table>");
    expect(body).toBe("Plans\n\n| Tool | Price |\n| ---- | ----- |\n| A    | $1    |");
  });

  it("makes links absolute and FAQ questions headings", () => {
    expect(convert('<p><a href="/demo">Demo</a></p>').body).toBe("[Demo](https://example.com/demo)");
    expect(convert("<details><summary>Is it free?</summary><p>No.</p></details>").body).toBe("### Is it free?\n\nNo.");
  });

  it("drops site chrome but keeps an article's title block", () => {
    const { body } = convert('<header><nav>Menu</nav><a href="/">SupoClip</a></header><header><h1>Title</h1></header><p>Text<svg></svg></p><p aria-hidden="true">Decoration</p><button>Copy</button><footer>Legal</footer>');
    expect(body).toBe("# Title\n\nText");
  });

  it("spaces out links and turns link cards into one line", () => {
    expect(convert('<p><a href="/a">A</a><a href="/b">B</a></p>').body).toBe("[A](https://example.com/a) · [B](https://example.com/b)");
    expect(convert('<a href="/a"><span>Guide</span><h3>Title</h3><p>What this guide explains, in one sentence.</p></a>').body)
      .toBe("[Title](https://example.com/a): What this guide explains, in one sentence.");
  });

  it("keeps a heading with a line break on one line", () => {
    expect(convert("<h1>Long videos<br/>into clips</h1>").body).toBe("# Long videos into clips");
  });

  it("leaves out links that jump within the page", () => {
    expect(convert('<p>Text</p><a href="#faq">FAQ</a>').body).toBe("Text");
  });

  it("reads around an app mock-up on a page with no <main> of its own", () => {
    const html = "<html><body><section><h1>Offer</h1></section><div><main><h1>Mock-up</h1></main></div><section><h2>Pricing</h2></section></body></html>";
    expect(htmlToMarkdown(html, "https://example.com/").body).toBe("# Offer\n\n## Pricing");
  });

  it("refuses a page with no main content", () => {
    expect(() => htmlToMarkdown("<p>Loading</p>", "https://example.com/")).toThrow(/No <main>/);
  });
});
