import Link from "next/link";
import { CheckIcon, ClipIcon } from "@/components/icons";

import { LinkField } from "@/components/landing-combined/link-field";
import { CreatorToolPage, toolMetadata } from "@/components/marketing/creator-tool-page";
import { isLandingOnlyModeEnabled } from "@/lib/app-flags";
import { DEMO_CLIPS, DEMO_PUBLISHED_AT, getDemoSourceMomentUrl } from "@/lib/demo";
import { getSiteUrl } from "@/lib/site";

const path = "/free-ai-clipper-no-watermark";
const clip = DEMO_CLIPS[0];
export const metadata = toolMetadata(path, "Free AI Video Clipper Without a Watermark",
  "Make one captioned vertical clip from your own video for free. See a real example and check the 720p download, signup and editing limits before you start.");

export default function FreeClipperPage() {
  const video = {
    "@context": "https://schema.org",
    "@type": "VideoObject",
    name: clip.hook,
    description: "Shortened web preview of a vertical podcast clip with captions made in SupoClip.",
    thumbnailUrl: getSiteUrl() + clip.poster,
    contentUrl: getSiteUrl() + clip.src,
    duration: `PT${clip.previewSeconds}S`,
    uploadDate: DEMO_PUBLISHED_AT,
  };

  return (
    <CreatorToolPage path={path}>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(video).replace(/</g, "\\u003c") }} />
      <section className="grid items-center gap-10 md:grid-cols-[1.5fr_1fr]">
        <div className="min-w-0 space-y-6">
          <p className="flex items-center gap-2 text-xs font-semibold uppercase tracking-widest"><ClipIcon className="size-4" />First clip free</p>
          <h1 className="font-display text-4xl leading-[1.08] font-bold tracking-tight text-balance sm:text-6xl">Free AI video clipper without a watermark</h1>
          <p className="max-w-xl text-lg leading-8 text-muted-foreground">Turn a podcast, interview or stream into one captioned vertical highlight. SupoClip picks the moment, follows the speaker and gives you a clean 720p download.</p>
          <LinkField submitLabel="Get my clip" authEnabled={!isLandingOnlyModeEnabled} className="max-w-xl" />
          <p className="max-w-lg text-sm leading-6 text-muted-foreground">Paste a YouTube, Twitch or Kick recording you can reuse, or upload after signup. One preview for eligible new accounts with a verified email. No card required.</p>
        </div>
        <figure className="mx-auto w-full max-w-[290px]">
          <video aria-label={clip.hook} controls playsInline preload="none" src={clip.src} poster={clip.poster} width={540} height={960}
            className="aspect-[9/16] w-full rounded-3xl bg-black shadow-xl" />
          <figcaption className="mt-4 text-center text-sm text-muted-foreground">{clip.previewSeconds}s web preview · <a className="underline underline-offset-4" href={getDemoSourceMomentUrl(clip)}>Watch the original</a></figcaption>
        </figure>
      </section>
      <section className="grid gap-8 border-y py-10 md:grid-cols-2">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">What comes with the free clip?</h2>
          <ul className="mt-5 space-y-3 text-muted-foreground">
            {["One 9:16 highlight with automatic captions", "A downloadable file with no SupoClip logo", "The option to watch and share the finished clip"].map((item) => (
              <li key={item} className="flex gap-3"><CheckIcon className="mt-1 size-4 shrink-0 text-foreground" />{item}</li>
            ))}
          </ul>
        </div>
        <div className="space-y-3 leading-7">
          <h2 className="text-2xl font-bold tracking-tight">When do I need a plan?</h2>
          <p className="text-muted-foreground">The hosted preview is a one-time offer. To choose other moments, edit a caption or render again, you’ll need a <Link className="underline underline-offset-4" href="/#pricing">paid plan</Link>. Preview availability depends on daily capacity and source length.</p>
          <p className="text-muted-foreground">Want to run more clips on your own hardware? Read the <Link className="underline underline-offset-4" href="/blog/self-host-supoclip-docker">self-hosting guide</Link>.</p>
        </div>
      </section>
      <section className="max-w-3xl space-y-4">
        <h2 className="text-2xl font-bold tracking-tight">Pick a recording that works in one take</h2>
        <p className="leading-8 text-muted-foreground">Try an interview where the guest explains a single decision. A sentence like “We cut the intro because viewers left before the first question” also works outside the episode. If your best moment depends on a slide or a silent replay, check the crop and the context before posting.</p>
        <Link className="font-medium underline underline-offset-4" href="/examples">Watch more clips before signing up</Link>
      </section>
    </CreatorToolPage>
  );
}
