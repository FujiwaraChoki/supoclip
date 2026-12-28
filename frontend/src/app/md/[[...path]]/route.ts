import { getSiteUrl } from "@/lib/site";
import { getMarkdownPage, markdownHeaders } from "@/server/agent-markdown";

export const dynamic = "force-dynamic";

/** Markdown copies of the public pages. Reached through the rewrites in `lib/markdown-paths.ts`. */
export async function GET(_request: Request, { params }: { params: Promise<{ path?: string[] }> }) {
  const path = `/${((await params).path ?? []).join("/")}`;
  const page = getMarkdownPage(path);
  if (!page) {
    return new Response(`# Page not found\n\nEvery page is listed at ${getSiteUrl()}/llms.txt\n`, {
      status: 404,
      headers: { "Content-Type": "text/markdown; charset=utf-8" },
    });
  }
  return new Response(await page, { headers: markdownHeaders(path) });
}
