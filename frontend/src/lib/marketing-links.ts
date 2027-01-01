import type { Locale } from "@/i18n/config";
import { GUIDE_LOCALES } from "@/lib/localized-guides";

/**
 * Single registry of indexable marketing pages. The landing page, footer,
 * SEO pages, and blog all link from here so new pages are never orphaned.
 */
export type MarketingLinkGroup = "product" | "guide" | "comparison";

export interface MarketingLink {
  /** Supported locales for partially-translated editorial destinations; omit when covered in all app locales. */
  languages?: readonly Locale[];
  href: string;
  group: MarketingLinkGroup;
  eyebrow: string;
  title: string;
  /** Short footer label. */
  label: string;
  description: string;
  /** Hand-picked next reads, in priority order. */
  related: string[];
}

export const SELF_HOSTING_GUIDE_HREF = "/blog/self-host-supoclip-docker";
export const OPUSCLIP_COMPARISON_HREF = "/blog/supoclip-vs-opusclip";

export const marketingLinks: MarketingLink[] = [
  {
    href: "/blog/best-ai-clipper-2027", languages: ["en"], group: "comparison", eyebrow: "2027 buyer’s guide",
    title: "Which AI clipper fits your footage?", label: "Best AI clipper in 2027",
    description: "Compare five tools and check your monthly workload against plan limits.",
    related: ["/free-ai-clipper-no-watermark", "/blog/open-source-opusclip-alternatives", "/blog/supoclip-vs-opusclip-klap-vizard"],
  },
  {
    href: "/blog/open-source-opusclip-alternatives", languages: ["en"], group: "comparison", eyebrow: "GitHub guide",
    title: "Switch from OpusClip to open-source tools", label: "OpusClip alternatives on GitHub",
    description: "Recreate one interview clip before moving a whole channel.",
    related: ["/blog/self-hosted-video-clipping", "/blog/self-host-supoclip-docker", "/blog/open-source-video-clippers"],
  },
  {
    href: "/youtube-shorts-planner", languages: ["en"], group: "product", eyebrow: "Free tool",
    title: "Plan a week of YouTube Shorts", label: "YouTube Shorts planner",
    description: "Turn clip ideas into a calendar you can download.",
    related: ["/blog/schedule-week-of-youtube-shorts", "/youtube-shorts-clipper", "/blog/podcast-to-shorts"],
  },
  {
    href: "/free-ai-clipper-no-watermark", languages: ["en"], group: "product", eyebrow: "Free preview",
    title: "Make your first clip without a watermark", label: "Free AI clipper",
    description: "Watch an example and see what you can download for free.",
    related: ["/demo", "/blog/best-ai-clipper-2027", "/youtube-shorts-planner"],
  },
  {
    href: "/blog/klap-alternative", languages: ["en"], group: "comparison", eyebrow: "Podcast editing",
    title: "Klap vs SupoClip for interviews", label: "Klap alternative",
    description: "Compare framing and editing time per usable podcast clip.",
    related: ["/blog/podcast-to-shorts", "/blog/vizard-alternative", "/blog/supoclip-vs-opusclip-klap-vizard"],
  },
  {
    href: "/blog/vizard-alternative", languages: ["en"], group: "comparison", eyebrow: "Webinar review",
    title: "Vizard vs SupoClip for webinars", label: "Vizard alternative",
    description: "Keep a webinar edit ready for late corrections.",
    related: ["/blog/repurpose-webinar-clips", "/blog/klap-alternative", "/blog/self-hosted-video-clipping"],
  },
  {
    href: "/blog/self-hosted-video-clipping", languages: ["en"], group: "guide", eyebrow: "Self-hosting",
    title: "What leaves your clipping server?", label: "Local video clipping",
    description: "Check where audio, transcripts and exports go.",
    related: [SELF_HOSTING_GUIDE_HREF, "/blog/open-source-video-clippers", "/open-source-video-clipper"],
  },
  {
    href: "/blog/how-to-make-money-clipping", languages: ["en"], group: "guide", eyebrow: "Make money clipping",
    title: "How to make money clipping", label: "Make money clipping",
    description: "How Whop Content Rewards, client retainers, and platform rules actually pay—with an interactive calculator.",
    related: ["/blog/how-to-clip-gta-6", "/blog/podcast-to-shorts", "/blog/find-best-moments-in-video"],
  },
  {
    href: "/blog/how-to-clip-gta-6", languages: GUIDE_LOCALES, group: "guide", eyebrow: "GTA 6 clipping",
    title: "How to clip GTA 6", label: "How to clip GTA 6",
    description: "What clipping campaigns pay, Rockstar's rules, and the workflow from VOD to vertical clips.",
    related: ["/blog/how-to-make-money-clipping", "/blog/twitch-vod-to-shorts", "/blog/find-best-moments-in-video"],
  },
  {
    href: "/blog/tiktok-publishing-is-live", languages: ["en"], group: "guide", eyebrow: "Product update",
    title: "TikTok publishing is now live in SupoClip", label: "TikTok publishing",
    description: "Connect TikTok, publish to TikTok and YouTube together on the web, and schedule ahead on Creator.",
    related: ["/blog/schedule-week-of-youtube-shorts", "/blog/word-by-word-video-captions", "/youtube-shorts-clipper"],
  },
  {
    href: "/demo",
    group: "product",
    eyebrow: "Demo",
    title: "See real clips SupoClip made from a long video",
    label: "Demo",
    description: "Watch the output, then jump to each moment in the original source video.",
    related: ["/ai-video-clipper", "/youtube-shorts-clipper", "/free-ai-clipper-no-watermark"],
  },
  {
    href: "/ai-video-clipper",
    group: "guide",
    eyebrow: "AI Video Clipping",
    title: "AI video clipper for Shorts, Reels, and TikTok",
    label: "AI video clipper",
    description: "How SupoClip finds moments, scores candidates, reframes faces, and adds captions.",
    related: ["/blog/best-ai-clipper-2027", "/blog/podcast-to-shorts", "/youtube-shorts-clipper"],
  },
  {
    href: "/youtube-shorts-clipper",
    group: "guide",
    eyebrow: "YouTube to Shorts",
    title: "Repurpose long YouTube videos into Shorts",
    label: "YouTube Shorts clipper",
    description: "A practical workflow for selecting, captioning, reframing, and reviewing clips.",
    related: ["/demo", "/youtube-shorts-planner", "/blog/word-by-word-video-captions"],
  },
  {
    href: "/open-source-video-clipper",
    group: "guide",
    eyebrow: "Open Source",
    title: "Open-source video clipper you can control",
    label: "Open-source clipper",
    description: "What self-hosting changes about control, model providers, and infrastructure.",
    related: ["/blog/open-source-video-clippers", SELF_HOSTING_GUIDE_HREF, "/blog/open-source-opusclip-alternatives"],
  },
  {
    href: SELF_HOSTING_GUIDE_HREF,
    group: "guide",
    eyebrow: "Self-Hosting Guide",
    title: "Self-host SupoClip with Docker Compose",
    label: "Self-hosting guide",
    description: "Requirements, environment variables, first boot, a fully local setup, and production checks.",
    related: ["/open-source-video-clipper", "/blog/self-hosted-video-clipping", "/youtube-shorts-clipper"],
  },
  {
    href: "/blog/supoclip-vs-opusclip-klap-vizard", languages: ["en"], group: "comparison", eyebrow: "Comparison",
    title: "SupoClip vs OpusClip vs Klap vs Vizard", label: "SupoClip vs OpusClip, Klap, Vizard",
    description: "Free plans, price per hour or clip, exports and publishing across four AI clippers.",
    related: ["/blog/free-opusclip-alternatives", "/blog/klap-alternative", "/blog/vizard-alternative"],
  },
  {
    href: "/blog/free-opusclip-alternatives", languages: ["en"], group: "comparison", eyebrow: "Comparison",
    title: "Best free OpusClip alternatives", label: "Free OpusClip alternatives",
    description: "What the free tiers of hosted clippers include, and open-source tools with no watermark.",
    related: ["/blog/supoclip-vs-opusclip-klap-vizard", "/blog/open-source-video-clippers", SELF_HOSTING_GUIDE_HREF],
  },
  {
    href: OPUSCLIP_COMPARISON_HREF,
    group: "comparison",
    eyebrow: "Comparison",
    title: "Compare SupoClip and OpusClip on one interview",
    label: "SupoClip vs OpusClip",
    description: "Check source minutes, watermarks and editing effort using two example clips.",
    related: ["/blog/supoclip-vs-opusclip-klap-vizard", SELF_HOSTING_GUIDE_HREF, "/blog/best-free-opusclip-alternative"],
  },
  {
    href: "/blog/best-free-opusclip-alternative",
    group: "comparison",
    eyebrow: "Comparison",
    title: "Free OpusClip alternative: costs and tradeoffs",
    label: "Self-hosted OpusClip alternative",
    description: "Understand the compute, provider costs, and maintenance behind a self-hosted workflow.",
    related: ["/blog/free-opusclip-alternatives", OPUSCLIP_COMPARISON_HREF, "/blog/supoclip-vs-supo-live"],
  },
  {
    href: "/blog/supoclip-vs-supo-live",
    group: "comparison",
    eyebrow: "Comparison",
    title: "SupoClip vs supo.live: open-source control",
    label: "SupoClip vs supo.live",
    description: "Compare self-hosting, AI clipping, and editing workflows before choosing a video tool.",
    related: ["/open-source-video-clipper", SELF_HOSTING_GUIDE_HREF, OPUSCLIP_COMPARISON_HREF],
  },
  {
    href: "/blog/podcast-to-shorts", languages: GUIDE_LOCALES, group: "guide", eyebrow: "Podcast clips",
    title: "How to turn a podcast into 10 Shorts", label: "Podcast to Shorts",
    description: "Choose complete ideas, correct captions, and follow real clips back to the source.",
    related: ["/blog/automate-weekly-podcast-workflow", "/blog/how-much-time-does-ai-clipping-actually-save", "/blog/manage-short-form-content-for-five-clients"],
  },
  {
    href: "/blog/manage-short-form-content-for-five-clients", languages: ["en"], group: "guide", eyebrow: "Agency workflow",
    title: "Manage short-form content for five clients", label: "Manage five clients",
    description: "Budget source minutes and organize a weekly review and delivery calendar for five shows.",
    related: ["/blog/tiktok-publishing-is-live", "/blog/automate-weekly-podcast-workflow", "/blog/how-much-time-does-ai-clipping-actually-save"],
  },
  {
    href: "/blog/automate-weekly-podcast-workflow", languages: ["en"], group: "guide", eyebrow: "Automation workflow",
    title: "Automate a weekly podcast workflow", label: "Automate podcast workflow",
    description: "Queue highlights through the API or an assistant and review clips before scheduling.",
    related: ["/blog/podcast-to-shorts", "/blog/manage-short-form-content-for-five-clients", "/blog/schedule-week-of-youtube-shorts"],
  },
  {
    href: "/blog/how-much-time-does-ai-clipping-actually-save", languages: ["en"], group: "guide", eyebrow: "Time breakdown",
    title: "How much time does AI clipping actually save?", label: "AI clipping time saved",
    description: "Separate unattended processing time from active editing minutes with a timed interview test and stage-by-stage breakdown.",
    related: [OPUSCLIP_COMPARISON_HREF, "/blog/podcast-to-shorts", "/blog/manage-short-form-content-for-five-clients"],
  },
  {
    href: "/blog/find-best-moments-in-video", languages: GUIDE_LOCALES, group: "guide", eyebrow: "Highlight selection",
    title: "Find the best moments in a long video", label: "Find video highlights",
    description: "Use a practical checklist for hooks, context, payoff, and clean boundaries.",
    related: ["/blog/podcast-to-shorts", "/blog/repurpose-webinar-clips", "/ai-video-clipper"],
  },
  {
    href: "/blog/twitch-vod-to-shorts", languages: GUIDE_LOCALES, group: "guide", eyebrow: "Stream clips",
    title: "Turn Twitch VODs into TikTok clips and Shorts", label: "Twitch VOD to Shorts",
    description: "Review spoken highlights, preserve gameplay context, and export vertical clips.",
    related: ["/blog/how-to-clip-gta-6", "/blog/find-best-moments-in-video", "/blog/word-by-word-video-captions"],
  },
  {
    href: "/blog/repurpose-webinar-clips", languages: ["en"], group: "guide", eyebrow: "Webinar repurposing",
    title: "Repurpose a webinar into social media clips", label: "Webinar clips",
    description: "Turn audience questions and useful answers into clips with readable slides and captions.",
    related: ["/blog/find-best-moments-in-video", "/blog/word-by-word-video-captions", "/blog/schedule-week-of-youtube-shorts"],
  },
  {
    href: "/blog/word-by-word-video-captions", languages: GUIDE_LOCALES, group: "guide", eyebrow: "Caption editing",
    title: "Add readable word-by-word captions to clips", label: "Word-by-word captions",
    description: "Correct the transcript, choose a style, and keep subtitles clear of platform controls.",
    related: ["/blog/podcast-to-shorts", "/blog/twitch-vod-to-shorts", "/blog/repurpose-webinar-clips"],
  },
  {
    href: "/blog/schedule-week-of-youtube-shorts", languages: ["en"], group: "guide", eyebrow: "Publishing workflow",
    title: "Create and schedule a week of YouTube Shorts", label: "Schedule YouTube Shorts",
    description: "Build a distinct batch, review each clip, and verify scheduled publication.",
    related: ["/blog/podcast-to-shorts", "/youtube-shorts-clipper", "/blog/repurpose-webinar-clips"],
  },
  {
    href: "/blog/open-source-video-clippers", languages: ["en"], group: "comparison", eyebrow: "Open-source comparison",
    title: "Open-source OpusClip alternatives", label: "Open-source alternatives",
    description: "SupoClip, AutoClip, OpenShorts and others: setup, offline use and licenses.",
    related: ["/open-source-video-clipper", SELF_HOSTING_GUIDE_HREF, OPUSCLIP_COMPARISON_HREF],
  },
];

export function getMarketingLink(href: string) {
  return marketingLinks.find((link) => link.href === href);
}

export function getMarketingLinks(group: MarketingLinkGroup) {
  return marketingLinks.filter((link) => link.group === group);
}

export function getRelatedMarketingLinks(href: string): MarketingLink[] {
  return (getMarketingLink(href)?.related ?? [])
    .map(getMarketingLink)
    .filter((link): link is MarketingLink => Boolean(link));
}
