/**
 * Public pages that also exist as Markdown for AI agents. next.config.ts imports this file, so it
 * must stay free of `@/` imports. `markdown-paths.test.ts` fails when the sitemap has a page this misses.
 */
export const MARKDOWN_STATIC_PATHS = [
  "/",
  "/demo",
  "/examples",
  "/ai-video-clipper",
  "/open-source-video-clipper",
  "/youtube-shorts-clipper",
  "/free-ai-clipper-no-watermark",
  "/youtube-shorts-planner",
  "/blog",
  "/downloads",
  "/faq",
  "/changelog",
  "/affiliate",
  "/privacy",
  "/terms",
] as const;

/** `/faq` → `/faq.md`; the home page is `/index.md`. */
export function markdownPath(path: string): string {
  return path === "/" || path === "" ? "/index.md" : `${path}.md`;
}

const names = MARKDOWN_STATIC_PATHS.filter((path) => path !== "/").map((path) => path.slice(1)).join("|");
const wantsMarkdown = [{ type: "header" as const, key: "accept", value: ".*text/markdown.*" }];

/** `/page.md`, and the page's own URL when the client asks for `text/markdown`. */
export const markdownRewrites = [
  // Written for agents, not a copy of the page people see at /learn.
  { source: "/learn.md", destination: "/learn/agent-guide" },
  { source: "/index.md", destination: "/md" },
  { source: "/:path*.md", destination: "/md/:path*" },
  { source: "/", has: wantsMarkdown, destination: "/md" },
  { source: `/:page(${names})`, has: wantsMarkdown, destination: "/md/:page" },
  { source: "/blog/:slug", has: wantsMarkdown, destination: "/md/blog/:slug" },
];
