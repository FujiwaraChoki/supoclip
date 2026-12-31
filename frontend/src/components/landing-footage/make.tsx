"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";

import { SearchIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { clock, EPISODES, still } from "./episodes";
import { DISPLAY, Heading, SECTION } from "./kit";
import { useOnScreen } from "./use-on-screen";

const EPISODE = EPISODES.find(({ id }) => id === "mars")!;
/** The five moments of the picture, in the order they are said in the episode. */
const MOMENTS = [1, 5, 2, 4, 3].map((n) => still(`mars-${n}`));

/**
 * How each kind uses the episode, in percent of its length: one range per moment (null: not used).
 * `joined` kinds put every range into one clip; `kept` is the part a trailer holds back.
 */
type Range = [from: number, to: number] | null;
const ORDER = ["highlights", "series", "topic", "recap", "trailer"] as const;
type Kind = (typeof ORDER)[number];
const KINDS: Record<Kind, { ranges: Range[]; joined?: boolean; kept?: [number, number] }> = {
  highlights: { ranges: [[4, 12], null, [44, 53], null, [83, 92]] },
  series: { ranges: [[17, 31], [31, 45], [45, 59], [59, 73], null] },
  topic: { ranges: [[7, 13], [32, 40], null, [58, 65], [85, 94]] },
  recap: { ranges: [[4, 10], [23, 29], [43, 49], [64, 70], [88, 94]], joined: true },
  trailer: { ranges: [[8, 11], [27, 31], [45, 48], [61, 65], null], joined: true, kept: [80, 96] },
};

const NEXT_KIND_MS = 5500;
const NEXT_PICTURE_MS = 1100;
/** Of the picture's width; a clip is 16:9 of that high, and the tallest one sets the height. */
const ONE_CLIP = 28;
const EASE = [0.22, 1, 0.36, 1] as const;

function layout(kind: Kind) {
  const { ranges, joined } = KINDS[kind];
  const used = ranges.filter(Boolean).length;
  const gap = kind === "series" ? 1 : used > 3 ? 4 : 8;
  const width = joined ? ONE_CLIP : Math.min(ONE_CLIP, (100 - gap * (used - 1)) / used);
  const start = (100 - used * width - (used - 1) * gap) / 2;
  let place = 0;
  return ranges.map((range) => {
    const left = joined ? (100 - width) / 2 : start + place * (width + gap);
    if (range) place += 1;
    return { range, left: Math.min(left, 100 - width), width, number: place };
  });
}

/** One episode, and what each kind of clip takes from it. */
export function Make({ children }: { children?: ReactNode }) {
  const t = useTranslations("marketing.footage.make");
  const reducedMotion = usePrefersReducedMotion();
  const picture = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(picture);
  const [kind, setKind] = useState<Kind>("highlights");
  // Goes through the kinds until somebody picks one.
  const [held, setHeld] = useState(false);
  const [tick, setTick] = useState(0);
  const moving = onScreen && !reducedMotion;
  const pieces = layout(kind);
  const { joined, kept } = KINDS[kind];
  const used = pieces.filter(({ range }) => range).length;
  const transition = reducedMotion ? { duration: 0 } : { duration: 0.8, ease: EASE };

  useEffect(() => {
    if (!moving || held) return;
    const timer = setTimeout(() => setKind(ORDER[(ORDER.indexOf(kind) + 1) % ORDER.length]), NEXT_KIND_MS);
    return () => clearTimeout(timer);
  }, [moving, held, kind]);

  useEffect(() => {
    setTick(0);
    if (!moving || !joined) return;
    const timer = setInterval(() => setTick((now) => now + 1), NEXT_PICTURE_MS);
    return () => clearInterval(timer);
  }, [moving, joined, kind]);

  return (
    <section id="make" className={cn(SECTION, "scroll-mt-8 border-t bg-canvas")}>
      <div className="mx-auto max-w-6xl">
        <Heading title={t("title")} center />
        <div className="mt-10 grid items-center gap-8 lg:grid-cols-[2fr_3fr] lg:gap-16">
          <div ref={picture} aria-hidden className="@container min-w-0 lg:order-last">
            <div className="flex h-8 items-center justify-between gap-4 text-sm">
              <span className="truncate text-muted-foreground">{EPISODE.name} <span className="tabular-nums">{clock(EPISODE.seconds)}</span></span>
              {kind === "topic" ? (
                <span className="flex shrink-0 items-center gap-1.5 rounded-full border bg-background px-3 py-1 font-medium"><SearchIcon className="size-3.5" />{t("topicExample")}</span>
              ) : (
                <span className="min-w-0 truncate font-medium">{t(`modes.${kind}.result`)}</span>
              )}
            </div>

            <div className="relative mt-3 h-[13cqw]">
              <div className="absolute inset-0 flex overflow-hidden rounded-xl bg-black">
                {Array.from({ length: 5 }, (_, i) => (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img key={i} src={EPISODE.still} alt="" loading="lazy" className="h-full min-w-0 flex-1 object-cover opacity-30 grayscale" />
                ))}
              </div>
              {pieces.map(({ range }, i) => (
                <motion.span
                  key={i}
                  initial={false}
                  animate={range ? { left: `${range[0]}%`, width: `${range[1] - range[0]}%`, opacity: 1 } : { opacity: 0 }}
                  transition={transition}
                  className="absolute -inset-y-1 overflow-hidden rounded-md ring-2 ring-foreground"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={MOMENTS[i]} alt="" loading="lazy" className="size-full object-cover" />
                </motion.span>
              ))}
              {kept && (
                <motion.span
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={transition}
                  style={{ left: `${kept[0]}%`, width: `${kept[1] - kept[0]}%` }}
                  className="absolute -inset-y-1 rounded-md bg-background ring-2 ring-foreground ring-inset [background-image:repeating-linear-gradient(135deg,transparent_0_5px,var(--border)_5px_7px)]"
                />
              )}
            </div>

            {/* From each part of the episode to the clip it lands in. */}
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="mt-1 block h-[9cqw] w-full">
              {pieces.map(({ range, left, width }, i) => {
                const from = range ? (range[0] + range[1]) / 2 : left + width / 2;
                const to = left + width / 2;
                return (
                  <motion.path
                    key={i}
                    initial={false}
                    animate={{ d: `M ${from} 0 C ${from} 60, ${to} 40, ${to} 100`, opacity: range ? 1 : 0 }}
                    transition={transition}
                    fill="none"
                    vectorEffect="non-scaling-stroke"
                    className="stroke-foreground/35 stroke-[1.5]"
                  />
                );
              })}
            </svg>

            <div className="relative" style={{ height: `${(ONE_CLIP * 16) / 9}cqw` }}>
              {pieces.map(({ range, left, width, number }, i) => {
                const front = !joined || number - 1 === tick % used;
                return (
                  <motion.span
                    key={i}
                    initial={false}
                    animate={{ left: `${left}%`, width: `${width}%`, opacity: range ? 1 : 0, scale: range ? 1 : 0.85 }}
                    transition={transition}
                    style={{ zIndex: range && front ? 10 : number }}
                    className="absolute top-0 aspect-[9/16] overflow-hidden rounded-[2.4cqw] bg-black shadow-xl"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={MOMENTS[i]} alt="" loading="lazy" className="size-full object-cover" />
                    {kind === "series" && <span className="absolute left-[1.6cqw] top-[1.6cqw] flex size-[5.5cqw] items-center justify-center rounded-full bg-white font-display text-[2.8cqw] font-bold leading-none text-black">{number}</span>}
                    {joined && (
                      <span className="absolute inset-x-[1.8cqw] bottom-[1.8cqw] flex gap-[0.7cqw]">
                        {Array.from({ length: used }, (_, part) => <span key={part} className={cn("h-[0.8cqw] flex-1 rounded-full", part <= tick % used ? "bg-white" : "bg-white/35")} />)}
                      </span>
                    )}
                  </motion.span>
                );
              })}
            </div>
          </div>

          <div>
            <div role="group" aria-label={t("pick")} className="divide-y border-y">
              {ORDER.map((id) => {
                const on = id === kind;
                return (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={on}
                    onClick={() => { setHeld(true); setKind(id); }}
                    className={cn("block w-full py-3.5 text-left transition-colors", on ? "text-foreground" : "text-muted-foreground hover:text-foreground")}
                  >
                    <span className={cn(DISPLAY, "block text-2xl leading-tight")}>{t(`modes.${id}.name`)}</span>
                    <span className={cn("grid transition-[grid-template-rows,opacity] duration-500 motion-reduce:transition-none", on ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0")}>
                      <span className="overflow-hidden"><span className="block pt-1.5 text-base leading-relaxed text-pretty text-muted-foreground">{t(`modes.${id}.body`)}</span></span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
        {children}
      </div>
    </section>
  );
}
