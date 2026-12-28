import { buildLlmsTxt } from "@/lib/llms-txt";
import { getAllMarkdownPages } from "@/server/agent-markdown";

export const dynamic = "force-dynamic";

/** Every public page in one file, for agents that prefer a single request. */
export async function GET() {
  const body = [buildLlmsTxt(), ...(await getAllMarkdownPages())].join("\n\n");
  return new Response(body, {
    headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=3600" },
  });
}
