"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { MuteIcon, VolumeIcon } from "@/components/icons";

import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { DEMO_SOURCE } from "@/lib/demo";
import { CREDITS, CREDITS_LICENSE, FINISHED } from "./episode";
import { Heading, SECTION } from "./kit";

const LINK = "underline underline-offset-2 hover:text-foreground";

/** The finished clips, playing silently while on screen. Tapping one turns its sound on, one at a time. */
export function FinishedClips() {
  const t = useTranslations("marketing.combined.finished");
  const reducedMotion = usePrefersReducedMotion();
  const row = useRef<HTMLDivElement>(null);
  const [heard, setHeard] = useState<string | null>(null);

  useEffect(() => {
    if (!row.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting }) => {
      const video = target as HTMLVideoElement;
      if (!isIntersecting) {
        video.pause();
        setHeard((id) => (id === video.dataset.id ? null : id));
      } else if (!reducedMotion) void video.play()?.catch(() => {});
    }), { threshold: 0.35 });
    row.current.querySelectorAll("video").forEach((video) => observer.observe(video));
    return () => observer.disconnect();
  }, [reducedMotion]);

  const listen = (id: string, video: HTMLVideoElement | null) => {
    const on = heard !== id;
    setHeard(on ? id : null);
    if (!on || !video) return;
    // From the start, so the clip opens with its first sentence.
    video.currentTime = 0;
    void video.play()?.catch(() => {});
  };

  return (
    <section className={SECTION}>
      <Heading title={t("title")} body={t("body")} />
      <div ref={row} className="mx-auto mt-10 flex max-w-5xl snap-x snap-mandatory gap-4 overflow-x-auto px-[18vw] [scrollbar-width:none] max-sm:-mx-5 sm:grid sm:grid-cols-4 sm:gap-5 sm:px-0">
        {FINISHED.map(({ id, src, poster }) => {
          const on = heard === id;
          return (
            <button
              key={id}
              type="button"
              aria-label={t(on ? "mute" : "sound")}
              aria-pressed={on}
              onClick={(event) => listen(id, event.currentTarget.querySelector("video"))}
              className="relative aspect-[9/16] w-[64vw] shrink-0 snap-center overflow-hidden rounded-2xl bg-muted focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring sm:w-auto"
            >
              <video data-id={id} src={src} poster={poster} muted={!on} loop playsInline preload="none" className="size-full object-cover" />
              <span className="absolute bottom-3 right-3 flex size-11 items-center justify-center rounded-full bg-black/60 text-white">
                {on ? <VolumeIcon className="size-5" /> : <MuteIcon className="size-5" />}
              </span>
            </button>
          );
        })}
      </div>
      <p className="mx-auto mt-6 max-w-3xl text-center text-xs leading-relaxed text-muted-foreground">
        {t("credit")}{" "}
        {[DEMO_SOURCE, ...CREDITS].map(({ title, url }, i) => (
          <span key={url}>{i > 0 && " · "}<a href={url} target="_blank" rel="noopener noreferrer" lang="en" className={LINK}>{title}</a></span>
        ))}
        {" ("}<a href={CREDITS_LICENSE.url} target="_blank" rel="noopener noreferrer" className={LINK}>{CREDITS_LICENSE.name}</a>{")"}
      </p>
    </section>
  );
}
