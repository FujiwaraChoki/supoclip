"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { MuteIcon, VolumeIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { ALL_CLIPS, EPISODES } from "./episodes";
import { Heading, SECTION } from "./kit";

const MINUTES = Math.round(EPISODES.reduce((sum, { seconds }) => sum + seconds, 0) / 60);

/** Everything the four episodes became. A clip plays under the pointer, and with sound once it is pressed. */
export function ClipWall() {
  const t = useTranslations("marketing.footage.wall");
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLUListElement>(null);
  const [heard, setHeard] = useState<string | null>(null);

  useEffect(() => {
    if (!root.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => !entry.isIntersecting && setHeard(null));
    observer.observe(root.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    root.current?.querySelectorAll("video").forEach((video) => {
      if (video.dataset.clip !== heard) video.pause();
    });
  }, [heard]);

  return (
    <section id="examples" className={cn(SECTION, "scroll-mt-8 overflow-x-clip")}>
      <div className="mx-auto max-w-6xl">
        <Heading title={t("title", { minutes: MINUTES, count: ALL_CLIPS.length })} center />
      </div>
      <ul ref={root} className="-mx-5 mt-10 flex snap-x gap-3 overflow-x-auto scroll-px-(--edge) px-(--edge) pb-4 [--edge:1.25rem] [scrollbar-width:none] sm:-mx-8 sm:gap-4 sm:[--edge:2rem] xl:[--edge:max(2rem,calc((100vw-72rem)/2))]">
        {ALL_CLIPS.map((clip) => {
          const on = heard === clip.id;
          return (
            <li key={clip.id} className="w-[44vw] max-w-56 shrink-0 snap-start sm:w-56">
              <button
                type="button"
                aria-pressed={on}
                aria-label={t(on ? "mute" : "listen", { title: clip.title })}
                onClick={(event) => {
                  const video = event.currentTarget.querySelector("video");
                  setHeard(on ? null : clip.id);
                  if (!video || on) return;
                  video.currentTime = 0;
                  void video.play()?.catch(() => {});
                }}
                onPointerEnter={(event) => {
                  if (event.pointerType === "mouse" && !reducedMotion) void event.currentTarget.querySelector("video")?.play()?.catch(() => {});
                }}
                onPointerLeave={(event) => {
                  if (!on) event.currentTarget.querySelector("video")?.pause();
                }}
                className="relative block aspect-[9/16] w-full overflow-hidden rounded-2xl bg-black"
              >
                <video data-clip={clip.id} src={clip.src} poster={clip.poster} muted={!on} loop playsInline preload="none" className="size-full object-cover" />
                <span className="absolute bottom-2.5 right-2.5 flex size-9 items-center justify-center rounded-full bg-black/60 text-white">
                  {on ? <VolumeIcon className="size-4" /> : <MuteIcon className="size-4" />}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      <Link href="/examples" className="mx-auto mt-6 block w-fit text-sm font-medium"><span className="underline underline-offset-4">{t("more")}</span></Link>
      <p className="mx-auto mt-3 max-w-6xl text-center text-xs leading-relaxed text-muted-foreground">
        {t.rich("credit", { link: (text) => <a href="https://www.youtube.com/@joerogan" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">{text}</a> })}
      </p>
    </section>
  );
}
