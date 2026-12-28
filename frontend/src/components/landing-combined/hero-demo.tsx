"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { ArrowRightIcon, CaptionsIcon, ClipIcon, PublishIcon, SparklesIcon } from "@/components/icons";

import { SocialProviderIcon } from "@/components/social-provider-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { CLIP, clock, DEMO_CLIP_STILL, DEMO_RAW_STILL, DEMO_VIDEO, EPISODE_LENGTH, LOOKS, MOMENT_STARTS, RAW, type Look } from "./episode";
import { CTA } from "./kit";

const TABS = [
  { id: "clips", icon: ClipIcon, look: "max" },
  { id: "captions", icon: CaptionsIcon, look: "captions" },
  { id: "effects", icon: SparklesIcon, look: "max" },
  { id: "posting", icon: PublishIcon, look: "max" },
] as const;
const EFFECTS = ["off", "subtle", "max"] as const;
const TAB_MS = 6000;
// A Tuesday and a Thursday; only the weekday and time are shown.
const POSTS = [
  { provider: "youtube", at: new Date(2026, 9, 27, 18, 0) },
  { provider: "tiktok", at: new Date(2026, 9, 29, 12, 30) },
] as const;

/** The long video on the left, the finished clip on the right, both drawn from one playing file. */
export function HeroDemo() {
  const t = useTranslations("marketing.combined.demo");
  const locale = useLocale();
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLDivElement>(null);
  const [tab, setTab] = useState(0);
  const [effect, setEffect] = useState<Look>("max");
  const [touched, setTouched] = useState(false);
  const active = TABS[tab];
  const look: Look = active.id === "effects" ? effect : active.look;
  const shown = useRef(look);
  useEffect(() => { shown.current = look; }, [look]);

  // The tabs walk through themselves until someone picks one.
  useEffect(() => {
    if (touched || reducedMotion) return;
    const timer = setInterval(() => setTab((now) => (now + 1) % TABS.length), TAB_MS);
    return () => clearInterval(timer);
  }, [touched, reducedMotion]);

  useEffect(() => {
    const el = root.current;
    const video = el?.querySelector("video");
    const [raw, clip] = [...(el?.querySelectorAll("canvas") ?? [])].map((canvas) => canvas.getContext("2d"));
    if (!el || !video || !raw || !clip || typeof IntersectionObserver === "undefined") return;
    let frame = 0;
    const draw = () => {
      if (video.readyState > 1) {
        raw.drawImage(video, 0, 0, RAW.width, RAW.height, 0, 0, RAW.width, RAW.height);
        clip.drawImage(video, LOOKS[shown.current], 0, CLIP.width, CLIP.height, 0, 0, CLIP.width, CLIP.height);
      }
      frame = requestAnimationFrame(draw);
    };
    const observer = new IntersectionObserver(([entry]) => {
      cancelAnimationFrame(frame);
      if (!entry.isIntersecting) return video.pause();
      frame = requestAnimationFrame(draw);
      if (!reducedMotion) void video.play()?.catch(() => {});
    });
    observer.observe(el);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [reducedMotion]);

  const slot = new Intl.DateTimeFormat(locale, { weekday: "short", hour: "numeric", minute: "2-digit" });

  return (
    <div ref={root} className="relative mx-auto max-w-[62rem] sm:rounded-[2rem] sm:border sm:bg-canvas sm:px-10 sm:pb-10 sm:pt-6">
      <div role="tablist" aria-label={t("label")} className="relative mx-auto flex w-fit max-w-full gap-1 overflow-x-auto rounded-full border bg-background p-1 [scrollbar-width:none]">
        {TABS.map(({ id, icon: Icon }, i) => (
          <button
            key={id}
            type="button"
            role="tab"
            id={`demo-tab-${id}`}
            aria-selected={i === tab}
            aria-controls="demo-panel"
            onClick={() => { setTouched(true); setTab(i); }}
            className={cn("flex h-10 shrink-0 items-center gap-2 rounded-full px-3 text-sm font-medium transition-colors sm:px-4", i === tab ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}
          >
            <Icon className={"size-4 max-sm:hidden"} />
            {t(`tabs.${id}.name`)}
          </button>
        ))}
      </div>

      <div id="demo-panel" role="tabpanel" aria-labelledby={`demo-tab-${active.id}`} className="relative mt-6 flex flex-col items-center gap-4 sm:flex-row sm:gap-0">
        <div className="w-full min-w-0 flex-1 rounded-2xl border bg-background p-2 shadow-[0_24px_60px_-36px_rgb(28_25_23/0.45)]">
          <div className="relative aspect-video overflow-hidden rounded-xl bg-muted">
            {/* eslint-disable-next-line @next/next/no-img-element -- a still until the canvas covers it */}
            <img src={DEMO_RAW_STILL} alt="" className="absolute inset-0 size-full object-cover" />
            <canvas width={RAW.width} height={RAW.height} aria-hidden className="absolute inset-0 size-full" />
            {/* The part that becomes the clip. */}
            <span aria-hidden className={cn("absolute inset-y-0 left-[36.25%] w-[31.7%] rounded-md outline-[999px] outline-black/50 ring-2 ring-white transition-opacity duration-500", active.id === "clips" ? "opacity-100" : "opacity-0")} />
            <span className="absolute left-2.5 top-2.5 rounded-md bg-black/65 px-2 py-1 text-xs font-medium text-white">{t("raw")}</span>
            <span className="absolute bottom-2.5 right-2.5 rounded-md bg-black/65 px-2 py-1 text-xs font-medium tabular-nums text-white">{clock(EPISODE_LENGTH)}</span>
          </div>
          <div className="flex min-h-[5.75rem] flex-col justify-center gap-2.5 px-2.5 py-3">
            <p className="text-sm font-medium text-pretty">{t(`tabs.${active.id}.body`)}</p>
            {active.id === "clips" && (
              <div aria-hidden className="relative h-2.5 rounded-full bg-muted">
                {MOMENT_STARTS.map((at, i) => (
                  <span key={at} className="absolute inset-y-0 w-[3.5%] animate-in rounded-full bg-brand fade-in fill-mode-backwards" style={{ left: `${(at / EPISODE_LENGTH) * 100}%`, animationDelay: `${i * 140}ms` }} />
                ))}
              </div>
            )}
            {active.id === "captions" && (
              <p lang="en" className="truncate text-sm text-muted-foreground">I made the decision that no matter what, <mark className="rounded bg-brand-soft px-1 text-foreground">we would publish</mark> an episode on Monday</p>
            )}
            {active.id === "effects" && (
              <div className="flex w-fit gap-1 rounded-full bg-muted p-1">
                {EFFECTS.map((id) => (
                  <button key={id} type="button" aria-pressed={effect === id} onClick={() => { setTouched(true); setEffect(id); }} className={cn("h-8 rounded-full px-3.5 text-sm font-medium transition-colors", effect === id ? "bg-background shadow-sm" : "text-muted-foreground hover:text-foreground")}>
                    {t(`effects.${id}`)}
                  </button>
                ))}
              </div>
            )}
            {active.id === "posting" && (
              <div className="flex flex-wrap gap-2">
                {POSTS.map(({ provider, at }) => (
                  <span key={provider} className="flex h-8 items-center gap-2 rounded-full border px-3 text-sm tabular-nums">
                    {provider === "youtube" ? <YouTubeSmallIcon size={14} /> : <SocialProviderIcon provider={provider} className="size-4" />}
                    {slot.format(at)}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>

        <span aria-hidden className={cn("z-10 -mx-3 flex size-12 shrink-0 items-center justify-center rounded-full ring-4 ring-canvas max-sm:-my-8 max-sm:rotate-90", CTA)}>
          <ArrowRightIcon className="size-5" />
        </span>

        <div className="relative aspect-[9/16] w-52 shrink-0 overflow-hidden rounded-2xl bg-muted shadow-[0_30px_70px_-30px_rgb(28_25_23/0.6)] sm:w-[34%] sm:max-w-[16rem]">
          {/* eslint-disable-next-line @next/next/no-img-element -- a still until the canvas covers it */}
          <img src={DEMO_CLIP_STILL} alt={t("clipAlt")} className="absolute inset-0 size-full object-cover" />
          <canvas width={CLIP.width} height={CLIP.height} aria-hidden className="absolute inset-0 size-full" />
        </div>
        <video src={DEMO_VIDEO} muted loop playsInline preload="auto" aria-hidden tabIndex={-1} className="pointer-events-none absolute size-px opacity-0" />
      </div>
    </div>
  );
}
