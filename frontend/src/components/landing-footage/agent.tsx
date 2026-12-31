"use client";

import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import { useLocale, useTranslations } from "next-intl";

import { ArrowUpIcon, CheckIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { EPISODES } from "./episodes";
import { useOnScreen } from "./use-on-screen";

const CLIPS = EPISODES.find(({ id }) => id === "space")!.clips;
/** The first three days of the calendar below the chat. */
const SLOTS = [new Date(2026, 9, 26, 9), new Date(2026, 9, 27, 18), new Date(2026, 9, 28, 12, 30)];
const LINES = ["ask1", "reply1", "ask2", "reply2"] as const;
/** When each line comes in once the chat is on screen; the clips follow the first reply, their times the second. */
const DELAY_MS = [200, 1100, 3000, 4000];

/** The agent at work: the chat on one side, the clips it makes and schedules on the other. */
export function AgentChat() {
  const t = useTranslations("marketing.footage.agent");
  const slot = new Intl.DateTimeFormat(useLocale(), { weekday: "short", hour: "numeric", minute: "2-digit" });
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(root);
  const [seen, setSeen] = useState(false);
  useEffect(() => { if (onScreen) setSeen(true); }, [onScreen]);

  useEffect(() => {
    root.current?.querySelectorAll("video").forEach((video) => {
      if (onScreen && !reducedMotion) void video.play()?.catch(() => {});
      else video.pause();
    });
  }, [onScreen, reducedMotion]);

  const enter = seen ? "motion-safe:animate-rise" : "motion-safe:opacity-0";
  const after = (ms: number) => ({ animationDelay: `${ms}ms` });

  return (
    <div ref={root} className="grid overflow-hidden rounded-[26px] border bg-card shadow-2xl lg:grid-cols-[2fr_3fr]">
      <div className="flex flex-col p-4 sm:p-6">
        <ol className="flex-1 space-y-5 pb-8">
          {LINES.map((line, i) => (
            <li key={line} style={after(DELAY_MS[i])} className={cn("flex gap-3", line.startsWith("ask") && "justify-end", enter)}>
              {line.startsWith("ask") ? (
                <p className="max-w-[88%] rounded-3xl rounded-br-md bg-primary px-4 py-2.5 leading-relaxed text-pretty text-primary-foreground">{t(line)}</p>
              ) : (
                <>
                  <Image src="/logo.png" alt="SupoClip" width={24} height={24} className="mt-0.5 size-6 shrink-0 rounded-md dark:invert" />
                  <p className="leading-relaxed text-pretty">{t(line)}</p>
                </>
              )}
            </li>
          ))}
        </ol>
        <div aria-hidden className="flex h-13 items-center justify-between rounded-full border bg-background pl-5 pr-1.5">
          <span className="h-5 w-0.5 bg-foreground motion-safe:animate-pulse" />
          <span className="flex size-10 items-center justify-center rounded-full bg-primary text-primary-foreground"><ArrowUpIcon className="size-4" /></span>
        </div>
      </div>

      <ul className="grid grid-cols-3 items-center gap-2 border-t bg-muted p-3 sm:gap-4 sm:p-6 lg:border-l lg:border-t-0">
        {CLIPS.map((clip, i) => (
          <li key={clip.id} style={after(DELAY_MS[1] + 350 + i * 180)} className={cn("relative aspect-[9/16] overflow-hidden rounded-xl bg-black shadow-xl sm:rounded-2xl", enter)}>
            <video src={clip.src} poster={clip.poster} muted loop playsInline preload="none" aria-label={clip.title} className="size-full object-cover" />
            <span style={after(DELAY_MS[3] + 300 + i * 180)} className={cn("absolute inset-x-1.5 bottom-1.5 flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg bg-white px-1 py-2 text-[10px] font-semibold leading-none tabular-nums text-black sm:inset-x-2.5 sm:bottom-2.5 sm:rounded-xl sm:py-2.5 sm:text-sm", enter)}>
              <CheckIcon className="size-3.5 max-sm:hidden" />
              {slot.format(SLOTS[i])}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
