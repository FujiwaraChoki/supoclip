import { blogPosts } from "@/lib/blog-posts";
import { htmlToMarkdown } from "@/lib/html-to-markdown";
import { MARKDOWN_STATIC_PATHS } from "@/lib/markdown-paths";
import { getSiteUrl } from "@/lib/site";

const TTL_MS = 60 * 60 * 1000;
const RENDER_TIMEOUT_MS = 15_000;
/** `/llms-full.txt` renders every page; keep that from crowding out visitors. */
const CONCURRENCY = 4;

const cache = new Map<string, { expires: number; markdown: Promise<string> }>();

/** Every page with a Markdown copy, and the only paths this server will render for one. */
export function listMarkdownPages(): string[] {
  return [...MARKDOWN_STATIC_PATHS, ...blogPosts.map((post) => `/blog/${post.slug}`)];
}

async function render(path: string): Promise<string> {
  // The page itself is the source, so its Markdown can't drift from what people read. Loopback, not the
  // request's Host header, which a client controls.
  const url = new URL(path, `http://127.0.0.1:${process.env.PORT || 3107}`);
  // One landing page, whatever test is running.
  if (path === "/") url.searchParams.set("landing", "control");
  const response = await fetch(url, {
    cache: "no-store",
    redirect: "error",
    headers: { accept: "text/html", "accept-language": "en" },
    signal: AbortSignal.timeout(RENDER_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`${path} answered ${response.status}`);

  const siteUrl = getSiteUrl();
  const page = htmlToMarkdown(await response.text(), `${siteUrl}${path}`);
  return [
    "---",
    `title: ${JSON.stringify(page.title)}`,
    `description: ${JSON.stringify(page.description)}`,
    `url: ${siteUrl}${path === "/" ? "" : path}`,
    ...(page.updated ? [`updated: ${page.updated.slice(0, 10)}`] : []),
    `index: ${siteUrl}/llms.txt`,
    "---",
    "",
    page.body,
    "",
  ].join("\n");
}

/** A public page as Markdown, or `null` when there is no such page. */
export function getMarkdownPage(path: string): Promise<string> | null {
  if (!listMarkdownPages().includes(path)) return null;
  const cached = cache.get(path);
  if (cached && cached.expires > Date.now()) return cached.markdown;
  const markdown = render(path);
  cache.set(path, { expires: Date.now() + TTL_MS, markdown });
  // A failed render is not an answer worth keeping.
  markdown.catch(() => cache.delete(path));
  return markdown;
}

export async function getAllMarkdownPages(): Promise<string[]> {
  const paths = listMarkdownPages();
  const pages: string[] = new Array(paths.length);
  let next = 0;
  await Promise.all(
    Array.from({ length: CONCURRENCY }, async () => {
      while (next < paths.length) {
        const index = next++;
        pages[index] = await getMarkdownPage(paths[index])!;
      }
    }),
  );
  return pages;
}

export function markdownHeaders(path?: string): HeadersInit {
  return {
    "Content-Type": "text/markdown; charset=utf-8",
    "Cache-Control": "public, max-age=3600",
    Vary: "Accept",
    // The HTML page stays the one search engines rank and people are sent to.
    ...(path ? { Link: `<${getSiteUrl()}${path === "/" ? "" : path}>; rel="canonical"` } : {}),
  };
}

