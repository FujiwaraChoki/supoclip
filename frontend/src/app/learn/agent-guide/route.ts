import { agentGuide } from "@/components/style-learning/agent-guide";

export const dynamic = "force-dynamic";

/** `/learn.md`: what somebody's own agent reads to add their clips to a run (lib/markdown-paths.ts). */
export function GET() {
  const api = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/+$/, "");
  return new Response(agentGuide(api), {
    headers: { "Content-Type": "text/markdown; charset=utf-8", "Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex" },
  });
}
