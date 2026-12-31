"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { ALL_CLIPS, still } from "./episodes";
import { DISPLAY, Heading, SECTION } from "./kit";
import { useOnScreen } from "./use-on-screen";

const MAIN = ALL_CLIPS.find(({ id }) => id === "space-2")!;
const NEXT = ["octopus-1", "mars-1", "octopus-3"].map(still);

/** Where the logo sits in the space it leaves free, 0 to 1, the way a preset stores it. */
type Place = { x: number; y: number };
const CORNERS: Place[] = [{ x: 0.94, y: 0.04 }, { x: 0.94, y: 0.96 }, { x: 0.06, y: 0.96 }, { x: 0.06, y: 0.04 }];
const NEXT_CORNER_MS = 2600;
const KEYS: Record<string, Place> = { ArrowLeft: { x: -0.05, y: 0 }, ArrowRight: { x: 0.05, y: 0 }, ArrowUp: { x: 0, y: -0.05 }, ArrowDown: { x: 0, y: 0.05 } };
const clamp = (value: number) => Math.min(1, Math.max(0, value));

/** Put the logo somewhere on one clip and it goes there on all of them: that is a preset. */
export function Look() {
  const t = useTranslations("marketing.footage.look");
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLDivElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const onScreen = useOnScreen(root);
  const [place, setPlace] = useState(CORNERS[0]);
  const [dragging, setDragging] = useState(false);
  // Wanders from corner to corner until somebody takes it.
  const [held, setHeld] = useState(false);

  useEffect(() => {
    if (!onScreen || held || reducedMotion) return;
    const timer = setInterval(() => setPlace((now) => CORNERS[(CORNERS.indexOf(now) + 1) % CORNERS.length]), NEXT_CORNER_MS);
    return () => clearInterval(timer);
  }, [onScreen, held, reducedMotion]);

  useEffect(() => {
    if (onScreen && !reducedMotion) void video.current?.play()?.catch(() => {});
    else video.current?.pause();
  }, [onScreen, reducedMotion]);

  const drag = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (!dragging) return;
    const logo = event.currentTarget;
    const frame = logo.parentElement!.getBoundingClientRect();
    setPlace({
      x: clamp((event.clientX - frame.left - logo.offsetWidth / 2) / (frame.width - logo.offsetWidth)),
      y: clamp((event.clientY - frame.top - logo.offsetHeight / 2) / (frame.height - logo.offsetHeight)),
    });
  };

  const logo = cn("absolute whitespace-nowrap rounded-full bg-white px-[5cqw] py-[2.6cqw] text-[6cqw] leading-none text-black shadow-lg", DISPLAY, !dragging && !reducedMotion && "transition-[left,top,transform] duration-700 ease-[cubic-bezier(0.22,1,0.36,1)]");
  const at = { left: `${place.x * 100}%`, top: `${place.y * 100}%`, transform: `translate(${-place.x * 100}%, ${-place.y * 100}%)` };
  const frame = "@container relative block aspect-[9/16] overflow-hidden bg-black";

  return (
    <section id="look" className={cn(SECTION, "scroll-mt-8")}>
      <div className="mx-auto grid max-w-6xl items-center gap-10 lg:grid-cols-2 lg:gap-16">
        <div>
          <Heading title={t("title")} body={t("drag")} />
        </div>
        <div ref={root} className="mx-auto w-full max-w-[31rem]">
          {/* The column is as wide as makes three clips and their two gaps (0.75rem) as high as the one they follow. */}
          <div className="grid grid-cols-[1fr_calc(25%-0.4rem)] gap-x-3">
            <div className={cn(frame, "rounded-3xl")}>
              <video ref={video} src={MAIN.src} poster={MAIN.poster} muted loop playsInline preload="none" className="size-full object-cover" />
              <button
                type="button"
                aria-label={t("drag")}
                onPointerDown={(event) => { event.currentTarget.setPointerCapture?.(event.pointerId); setHeld(true); setDragging(true); }}
                onPointerMove={drag}
                onPointerUp={() => setDragging(false)}
                onPointerCancel={() => setDragging(false)}
                onKeyDown={(event) => {
                  const step = KEYS[event.key];
                  if (!step) return;
                  event.preventDefault();
                  setHeld(true);
                  setPlace(({ x, y }) => ({ x: clamp(x + step.x), y: clamp(y + step.y) }));
                }}
                style={at}
                className={cn(logo, "cursor-grab touch-none select-none outline-offset-4 active:cursor-grabbing")}
              >
                {t("logo")}
              </button>
            </div>
            <div aria-hidden className="flex flex-col justify-between">
              {NEXT.map((src) => (
                <span key={src} className={cn(frame, "rounded-xl")}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={src} alt="" loading="lazy" className="size-full object-cover" />
                  <span style={at} className={logo}>{t("logo")}</span>
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
