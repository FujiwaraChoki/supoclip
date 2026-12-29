"use client";

import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { useTranslations } from "next-intl";

import { AgentMark, type AgentMood } from "@/components/agent/agent-mark";
import { buttonVariants } from "@/components/ui/button";
import { type Activity, shownOn } from "@/lib/activities";
import { cn } from "@/lib/utils";

const FACES: Record<Activity["state"], AgentMood> = { running: "idle", ready: "happy", failed: "sad" };
const EASE = [0.16, 1, 0.3, 1] as const;

function Ring({ activity: { progress, state } }: { activity: Activity }) {
  return (
    <span className="relative grid size-10 shrink-0 place-items-center" aria-hidden>
      <svg viewBox="0 0 40 40" fill="none" strokeWidth={2.5} className={cn("absolute inset-0 size-10 -rotate-90", progress === null && state === "running" && "animate-spin")}>
        <circle cx="20" cy="20" r="18.5" className="stroke-foreground/10" />
        <circle cx="20" cy="20" r="18.5" pathLength={100} strokeDasharray={100} strokeLinecap="round" strokeDashoffset={100 - 100 * (progress ?? 0.25)}
          className={cn("stroke-foreground transition-[stroke-dashoffset,opacity] duration-700", progress === 0 && "opacity-0")} />
      </svg>
      <AgentMark mood={FACES[state]} className="text-[7px]" />
    </span>
  );
}

function Card({ activity, calm, bar }: { activity: Activity; /** Only how far it is: its own page is open. */ calm: boolean; bar: boolean }) {
  const t = useTranslations("learning.activities");
  const { title, detail, state, href } = activity;
  return (
    <div className={cn("flex rounded-xl transition-[background-color,box-shadow] duration-700", bar ? "items-center" : "flex-col",
      calm ? "bg-transparent" : bar ? "bg-popover shadow-float" : "bg-background shadow-surface dark:bg-card")}>
      <div className="flex w-full min-w-0 flex-1 items-center gap-2.5 p-2.5">
        <Ring activity={activity} />
        <div className="min-w-0 flex-1">
          <p className={cn("text-[13.5px] font-semibold leading-snug", bar ? "truncate" : "text-balance")}>{title}</p>
          <p className={cn("text-[12.5px] leading-snug tabular-nums text-muted-foreground", bar && "truncate")}>{detail}</p>
        </div>
      </div>
      <div className={cn("grid transition-[grid-template-rows,opacity] duration-500 ease-out", calm ? "invisible grid-rows-[0fr] opacity-0" : "grid-rows-[1fr]")}>
        <div className="min-h-0 overflow-hidden">
          <Link href={href} aria-label={`${t("continue")}: ${title}`} tabIndex={calm ? -1 : undefined}
            className={cn(buttonVariants({ variant: state === "ready" ? "default" : "secondary", size: "sm" }), "font-semibold -outline-offset-2", bar ? "mr-2.5" : "mx-2.5 mb-2.5 flex")}>
            {t("continue")}
          </Link>
        </div>
      </div>
    </div>
  );
}

/**
 * What keeps going in the background: cards above the account menu, or slim bars above the tabs on a phone.
 * Loaded once there is something to show.
 */
export function ActivityCards({ activities, pathname, bar = false, className }: {
  activities: readonly Activity[]; pathname: string; bar?: boolean; className?: string;
}) {
  const t = useTranslations("learning.activities");
  const cards = activities.map((activity) => ({ activity, as: shownOn(activity, pathname) }))
    .filter(({ as }) => as !== null && !(bar && as === "progress"));
  return (
    <section aria-label={t("label")} hidden={!cards.length} className={className}>
      <AnimatePresence initial={false}>
        {cards.map(({ activity, as }) => (
          <motion.div key={activity.id} className="overflow-hidden px-px pb-px"
            initial={{ height: 0, opacity: 0, y: 10 }} animate={{ height: "auto", opacity: 1, y: 0, transitionEnd: { overflow: "visible" } }}
            exit={{ height: 0, opacity: 0, y: 10, overflow: "hidden" }} transition={{ duration: 0.5, ease: EASE }}>
            <div className="pt-2"><Card activity={activity} calm={as === "progress"} bar={bar} /></div>
          </motion.div>
        ))}
      </AnimatePresence>
    </section>
  );
}
