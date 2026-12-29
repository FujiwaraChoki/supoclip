import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { packageFile } from "../../../src/package.ts";
import { loadTheme } from "../../../src/runtime/index.ts";
import type { Theme } from "../../../src/types.ts";
import { parseTemplate } from "../../../src/template/index.ts";
import { expand } from "./helpers.ts";

/** What SupoClip writes for people whose own style it learned (backend/src/media/own_templates.py). */
const looks = JSON.parse(readFileSync(packageFile("tests", "fixtures", "looks", "looks.json"), "utf8")) as Record<string, { templates: Record<string, string>; theme: Theme }>;

const TAGS = '<img src=x onerror="alert(1)"></style>';
const LINES = { latin: ["this", "is", TAGS], arabic: ["كنت", "أعتقد", "دائما"], japanese: ["私は", "いつも", "お金を"] };

for (const [name, { templates, theme }] of Object.entries(looks)) {
  test(`the templates of a learned look are fine: ${name}`, () => {
    assert.equal(loadTheme(theme), theme);
    for (const [id, source] of Object.entries(templates)) {
      const { template, problems } = parseTemplate(source, id);
      assert.deepEqual(problems, []);
      assert.equal(template!.id, id);
      for (const [script, words] of Object.entries(LINES)) {
        const props = template!.kind === "caption" ? { words: words.map((text, i) => ({ text, key: i === 1 })) }
          : { before: words[0], key: words[1], after: words[2], joined: script === "japanese" };
        const at = template!.kind === "caption" ? Object.fromEntries(words.map((_, i) => [`words.${i}`, i * 0.3])) : {};
        const { html, problems: found } = expand(template!, props, at);
        assert.deepEqual(found, []);
        assert.ok(!html.includes("<img") && !html.includes("</style"), "words are text");
        assert.match(html, /dir="auto"/);
      }
    }
  });
}
