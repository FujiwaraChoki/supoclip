import { getPublicBillingPlans, getTeamBillingConfig } from "@/lib/billing-plans";
import { blogPosts } from "@/lib/blog-posts";
import { markdownPath } from "@/lib/markdown-paths";
import { seoPages } from "@/lib/seo-pages";
import { APP_STORE_URL, GITHUB_URL, HOSTED_MCP_URL, SOURCE_LICENSE_URL, getSiteUrl } from "@/lib/site";

const RAW_DOCS = "https://raw.githubusercontent.com/FujiwaraChoki/supoclip/main";

/** The index agents read first (https://llmstxt.org). Links go to Markdown copies of our pages. */
export function buildLlmsTxt(): string {
  const siteUrl = getSiteUrl();
  const page = (path: string, title: string, description: string) =>
    `- [${title}](${siteUrl}${markdownPath(path)}): ${description}`;
  const doc = (path: string, title: string, description: string) => `- [${title}](${RAW_DOCS}/${path}): ${description}`;
  const posts = (comparison: boolean) =>
    blogPosts
      .filter((post) => (post.category === "Comparison") === comparison)
      .map((post) => page(`/blog/${post.slug}`, post.title, post.description));
  const team = getTeamBillingConfig();

  return `# SupoClip

> SupoClip is a self-hostable OpusClip alternative: an AI video clipper with public source code that turns long videos (podcasts, interviews, webinars, streams) into captioned vertical clips for TikTok, Instagram Reels and YouTube Shorts. Run it yourself with Docker, or use the hosted app at ${siteUrl}.

Every page below is Markdown. Add \`.md\` to a public page's URL, or send \`Accept: text/markdown\`, to get the same page as text. Everything in one file: ${siteUrl}/llms-full.txt

## Facts

- **What it does:** transcribes a video, picks and scores the strongest moments, reframes them to 9:16 around faces, adds word-synced captions and a hook title, then opens each clip in a browser editor.
- **Inputs:** YouTube, Twitch and Kick links, and uploaded files.
- **Ways to run it:** hosted web app, iOS app, desktop app for Mac, Windows and Linux (alpha), self-hosted with Docker Compose, REST API, MCP server.
- **Self-hosting:** no watermark, no plan limits. Runs without cloud AI using local Whisper and Ollama, or with OpenAI, Google, Anthropic, OpenRouter, AssemblyAI or Soniox keys.
- **License:** SupoClip Noncommercial Source License 1.1. The source is public, and self-hosting is free for noncommercial use and for individual creators, including on their own monetized channels. Companies, agencies, client work and paid hosting need written permission. It is not an OSI-approved license; releases before November 18, 2026 keep the license they came with.
- **Hosted price:** ${getPublicBillingPlans().map((plan) => `${plan.name} $${plan.priceMonthly}/month (${plan.minuteLimit} minutes of source video, ${plan.resolution})`).join("; ")}; ${team.name} from $${team.priceMonthly}/month for ${team.includedSeats} seats. No watermark. There is no free hosted plan, but a new account's first clip is free, without a card.
- **Virality scores** rank candidate clips for review. They don't predict views.

## Product

${page("/", "SupoClip", "What the product does, features, pricing and common questions.")}
${seoPages.map((entry) => page(`/${entry.slug}`, entry.heading, entry.metaDescription)).join("\n")}
${page("/free-ai-clipper-no-watermark", "Free AI clipper", "How the free first clip works and what the download includes.")}
${page("/youtube-shorts-planner", "YouTube Shorts planner", "Plan a week of Shorts and export a calendar or spreadsheet.")}
${page("/demo", "Demo", "Real clips generated from a long interview, with source timestamps.")}
${page("/examples", "Examples", "More real clips from podcasts, gaming and vlogs.")}
${page("/downloads", "Desktop app", "Alpha app for Mac, Windows and Linux. Works with the hosted service or your own server.")}
${page("/faq", "FAQ", "Supported languages, processing and general questions.")}
${page("/changelog", "Changelog", "What changed, newest first.")}

## Comparisons

${posts(true).join("\n")}

## Guides

${page("/blog", "All articles", "Every comparison and guide.")}
${posts(false).join("\n")}

## Developer documentation

${doc("README.md", "README", "Overview, features and quick start.")}
${doc("docs/setup.md", "Setup", "Install with Docker, first-run checklist and updates.")}
${doc("docs/configuration.md", "Configuration", "Environment variables, AI and transcription providers.")}
${doc("docs/api-reference.md", "API reference", "REST endpoints and API keys.")}
${doc("mcp/README.md", "MCP server", `Tools and client setup. Hosted endpoint: ${HOSTED_MCP_URL}`)}
${doc("docs/architecture.md", "Architecture", "How the web app, API, queue and video pipeline fit together.")}
${doc("docs/troubleshooting.md", "Troubleshooting", "Fixes for common self-hosting problems.")}

## Elsewhere

- [Source code](${GITHUB_URL})
- [License](${SOURCE_LICENSE_URL})
- [iOS app](${APP_STORE_URL})

## Optional

${page("/affiliate", "Creator program", "How creators earn by recommending SupoClip.")}
${page("/privacy", "Privacy policy", "What the hosted service stores and why.")}
${page("/terms", "Terms of service", "Terms for the hosted service.")}
`;
}
