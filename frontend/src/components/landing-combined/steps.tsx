import { useTranslations } from "next-intl";
import { LinkIcon } from "@/components/icons";

import { SocialProviderIcon } from "@/components/social-provider-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { DEMO_CLIPS } from "@/lib/demo";
import { clock, FINISHED, RANKED } from "./episode";
import { CTA, Heading, SECTION } from "./kit";
import { SourceTile } from "./source-tile";
import { cn } from "@/lib/utils";

const POSTED = [
  { poster: DEMO_CLIPS[0].poster, provider: "youtube" },
  { poster: FINISHED[2].poster, provider: "tiktok" },
  { poster: DEMO_CLIPS[1].poster, provider: "youtube" },
] as const;

/** Paste, pick, post: three cards, each showing the thing it talks about. */
export function Steps() {
  const t = useTranslations("marketing.combined.steps");
  const visuals = {
    paste: (
      <div className="w-full space-y-4">
        <div className="flex h-12 items-center gap-2.5 rounded-full border bg-background px-4 text-sm shadow-sm">
          <LinkIcon className="size-4 shrink-0 text-muted-foreground" />
          <span lang="en" className="truncate">youtube.com/watch?v=OpANpfEjNw8</span>
        </div>
        <div className="flex justify-center gap-1.5 sm:gap-2.5">
          {(["youtube", "twitch", "kick", "upload"] as const).map((source) => (
            <SourceTile key={source} source={source} className="shadow-sm max-sm:size-12" />
          ))}
        </div>
      </div>
    ),
    pick: (
      <ul lang="en" className="w-full space-y-2">
        {RANKED.map(({ at, title, still, score }) => (
          <li key={at} className="flex items-center gap-3 rounded-xl border bg-background p-2 shadow-sm">
            {/* eslint-disable-next-line @next/next/no-img-element -- small stills */}
            <img src={still} alt="" loading="lazy" className="h-11 w-16 shrink-0 rounded-lg object-cover" />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium">{title}</span>
              <span className="text-xs tabular-nums text-muted-foreground">{clock(at)}</span>
            </span>
            <span className="rounded-lg bg-brand-soft px-2 py-1 text-sm font-semibold tabular-nums">{score}</span>
          </li>
        ))}
      </ul>
    ),
    post: (
      <div className="flex justify-center gap-3">
        {POSTED.map(({ poster, provider }) => (
          <span key={poster} className="relative block w-[5.5rem] overflow-hidden rounded-xl shadow-sm">
            {/* eslint-disable-next-line @next/next/no-img-element -- small stills */}
            <img src={poster} alt="" loading="lazy" className="aspect-[9/16] w-full object-cover" />
            <span className="absolute inset-x-1.5 bottom-1.5 flex h-7 items-center justify-center rounded-lg bg-white text-black">{provider === "youtube" ? <YouTubeSmallIcon size={14} /> : <SocialProviderIcon provider={provider} className="size-4" />}</span>
          </span>
        ))}
      </div>
    ),
  };

  return (
    <section id="how-it-works" className={cn(SECTION, "scroll-mt-8 border-y bg-canvas")}>
      <Heading title={t("title")} body={t("body")} />
      <ol className="mx-auto mt-10 grid max-w-6xl gap-5 md:grid-cols-3">
        {(["paste", "pick", "post"] as const).map((step, i) => (
          <li key={step} className="flex min-w-0 flex-col rounded-3xl border bg-background p-6">
            <h3 className="flex items-center gap-3 text-lg font-semibold tracking-tight">
              <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-full text-sm", CTA)}>{i + 1}</span>
              {t(`items.${step}.title`)}
            </h3>
            <p className="mt-2 leading-relaxed text-pretty text-muted-foreground">{t(`items.${step}.body`)}</p>
            <div aria-hidden={step === "pick" || undefined} className="mt-6 flex min-h-56 flex-1 items-center justify-center rounded-2xl bg-muted/60 p-4">{visuals[step]}</div>
          </li>
        ))}
      </ol>
    </section>
  );
}
