import Link from "next/link";

import { ArticleClipExamples } from "@/components/articles/article-clip-examples";
import { ArticleShell } from "@/components/articles/article-shell";
import { ClipperPlanCalculator } from "@/components/articles/clipper-plan-calculator";
import { CLIPPER_SOURCES } from "@/components/articles/clipper-sources";
import { articleClipGalleries, getArticleVideoObjects } from "@/lib/article-clips";
import { getPublicBillingPlans } from "@/lib/billing-plans";
import type { BlogPost } from "@/lib/blog-posts";
import { getSiteUrl } from "@/lib/site";

const { opusclip, klap, riverside, eklipse } = CLIPPER_SOURCES;

export function BestAiClipperArticle({ post }: { post: BlogPost }) {
  const [pro, creator] = getPublicBillingPlans();
  return (
    <ArticleShell
      post={post}
      breadcrumb="Best AI clipper in 2027"
      toc={[["picks", "Five picks"], ["calculator", "Plan calculator"], ["review", "Two real clips"], ["faq", "FAQ"]]}
      videos={getArticleVideoObjects(post.slug, getSiteUrl())}
      faqs={[
        { question: "Which free AI clipper exports without a watermark?", answer: "Eligible new SupoClip accounts can download one free 720p highlight without a watermark. For recurring use, consider self-hosting if you can run the processing yourself. OpusClip Free and Eklipse’s free AI Studio exports carry a watermark." },
        { question: "Can one tool make both podcast and gaming clips?", answer: "Yes, if the commentary tells the story. Test a stretch of gameplay with the microphone off before relying on a transcript-based clipper for a tournament." },
        { question: "Will the highest-scoring clip get the most views?", answer: "A score helps you choose what to review first. A strong opening can still lead into an answer that makes no sense without the original question. Watch the full cut before publishing." },
      ]}
      cta={{ title: "Try the same test on your footage", body: "Use a recording you know well and compare the first pick with the moment you would have chosen.", label: "See the free preview", href: "/free-ai-clipper-no-watermark" }}
    >
      <h2 id="picks">Which AI video clipper should you try first?</h2>
      <p>We make SupoClip. These picks reflect the workflows, export limits and US prices we checked on January 1, 2027. We used published product documentation for the other four tools. Only the SupoClip examples below are our own renders.</p>
      <h3>OpusClip for a ranked shortlist from a YouTube video</h3>
      <p>
        If you have an archive of hour-long talks and no timestamps, start with <a href={opusclip.tool}>OpusClip’s scored highlights</a>. Review the first few suggestions for overlap before sending them to your editor. The <a href={opusclip.pricing}>free plan</a> includes 60 credits and adds a watermark. Starter removes it. For a handoff to Premiere Pro or DaVinci Resolve, look at Pro.
      </p>
      <h3>SupoClip for captioned Shorts and self-hosting</h3>
      <p>
        Pick SupoClip if a producer needs to revise the transcript, crop and cut points in one project, or you want to <Link href="/blog/self-host-supoclip-docker">run the worker yourself</Link>. On the hosted service, the <Link href="/free-ai-clipper-no-watermark">free first clip</Link> lets you judge the automatic cut. Editing requires a paid plan. <Link href="/#pricing">Pro</Link> renders at {pro.resolution} and Creator at {creator.resolution}.
      </p>
      <h3>Klap for long recordings with few generated clips</h3>
      <p>
        <a href={klap.pricing}>Klap Basic</a> counts generated clips. A two-hour guest interview that produces eight drafts uses the same allowance as a twenty-minute update that produces eight. Generating twenty variations to find one good opening gets expensive quickly. Paid exports are watermark-free.
      </p>
      <h3>Riverside Magic Clips for a show recorded in Riverside</h3>
      <p>
        When a guest gives the best answers, use <a href={riverside.magicClips}>Magic Clips</a> to focus on that speaker or a topic and adjust the layout in the same workspace. <a href={riverside.pricing}>Riverside Pro</a> includes Magic Clips and watermark-free exports at $35 monthly. Check your existing plan before adding another subscription.
      </p>
      <h3>Eklipse for gaming highlights</h3>
      <p>
        For a match decided by a silent play, start with <a href={eklipse.pricing}>Eklipse</a>. Check support for your game and inspect a fast sequence with the scoreboard near the edge. Its <a href={eklipse.limits}>free AI Studio export</a> is watermarked at 720p. Premium costs $24.99 monthly and unlocks watermark-free 1080p.
      </p>
      <h2 id="calculator">How many videos fit on each plan?</h2>
      <p>
        Four 45-minute episodes take 180 source minutes. At 12 drafts per episode, that’s 48 generated clips. The same workload exceeds OpusClip Starter by 30 <a href={opusclip.credits}>processing credits</a> and leaves 52 drafts on Klap Basic. Try your numbers below.
      </p>
      <ClipperPlanCalculator pro={pro} />
      <p>If you only keep eight clips, divide the cost of a plan that covers the full batch by eight. A $29 subscription works out to $3.63 per published clip before editing time. Add the <Link href="/blog/how-much-time-does-ai-clipping-actually-save">time you spend fixing drafts</Link> to compare the real cost.</p>
      <h2 id="review">Would you publish the first cut?</h2>
      <p>Pick one answer that starts halfway through a thought and one moment that depends on something on screen. For each, write down the earliest word you need, the last word you want and the detail that must stay visible. Now compare the cuts with the source.</p>
      <ArticleClipExamples gallery={articleClipGalleries[post.slug]} />
      <p>Once you have several distinct clips, put their titles in the <Link href="/youtube-shorts-planner">weekly Shorts planner</Link>. If you need local processing, compare <Link href="/blog/open-source-opusclip-alternatives">open-source OpusClip alternatives on GitHub</Link>.</p>
    </ArticleShell>
  );
}
