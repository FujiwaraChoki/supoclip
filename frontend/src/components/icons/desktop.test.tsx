import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import * as icons from "./index";

// Render the real components so SVG attributes, opacity and fill rules match the browser.
// The checked-in result lets Cargo build the app without Node or a JSX parser.
test("desktop uses the web Soft Cut drawings", async () => {
  const small: string[] = [];
  const large: string[] = [];
  const names = new Set<string>();

  for (const Icon of Object.values(icons)) {
    const svg = renderToStaticMarkup(<Icon size={16} />);
    const name = svg.match(/data-icon="([a-z][a-z0-9-]*)"/)?.[1];
    if (!name || names.has(name)) throw new Error(`Missing or duplicate icon name: ${name}`);
    names.add(name);
    const id = name.replaceAll("-", "_").toUpperCase();
    const constant = (drawing: string) => `pub const ${id}: &str = r##"${drawing}"##;`;
    small.push(constant(svg));
    const detailed = renderToStaticMarkup(<Icon size={20} large />);
    if (detailed.includes('viewBox="0 0 20 20"')) large.push(`    ${constant(detailed)}`);
  }

  const source = [
    "//! Soft Cut icons generated from the web components. See desktop/README.md to regenerate.",
    "",
    ...small.sort(),
    "",
    "/// Detailed drawings for icons shown at 20 pixels or larger.",
    "pub mod large {",
    ...large.sort(),
    "}",
    "",
  ].join("\n");
  await expect(source).toMatchFileSnapshot("../../../../desktop/src/ui/icons.rs");
});
