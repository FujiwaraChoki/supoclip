import { afterEach, expect, it, vi } from "vitest";

import sitemap from "@/app/sitemap";
import { getSiteUrl } from "@/lib/site";
import { listMarkdownPages } from "@/server/agent-markdown";
import fixture from "@/test/fixtures/examples-manifest.json";

import { markdownPath, markdownRewrites } from "./markdown-paths";

afterEach(() => vi.unstubAllGlobals());

it("names the Markdown copy of a page", () => {
  expect(markdownPath("/")).toBe("/index.md");
  expect(markdownPath("/blog/podcast-to-shorts")).toBe("/blog/podcast-to-shorts.md");
});

it("has a Markdown copy of every page in the sitemap, and of nothing else", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(fixture)));
  const paths = (await sitemap()).map(({ url }) => url.slice(getSiteUrl().length) || "/");
  expect(listMarkdownPages().sort()).toEqual(paths.sort());
});

it("answers /learn.md with the guide for agents instead of a copy of a page", () => {
  const sources = markdownRewrites.map(({ source }) => source);
  expect(sources.indexOf("/learn.md")).toBeLessThan(sources.indexOf("/:path*.md"));
  expect(listMarkdownPages()).not.toContain("/learn");
});
