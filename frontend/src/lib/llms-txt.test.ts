import { expect, it } from "vitest";

import { listMarkdownPages } from "@/server/agent-markdown";

import { buildLlmsTxt } from "./llms-txt";
import { markdownPath } from "./markdown-paths";
import { getSiteUrl } from "./site";

it("links every public page's Markdown copy exactly once", () => {
  const text = buildLlmsTxt();
  for (const path of listMarkdownPages()) {
    expect(text.split(`](${getSiteUrl()}${markdownPath(path)})`), path).toHaveLength(2);
  }
});

it("states the license limits next to the self-hosting claim", () => {
  const text = buildLlmsTxt();
  expect(text).toContain("not an OSI-approved license");
  expect(text).toContain("There is no free hosted plan");
});
