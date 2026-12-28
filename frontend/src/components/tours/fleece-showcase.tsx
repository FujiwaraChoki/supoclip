"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { CheckIcon, MuteIcon, VolumeIcon } from "@/components/icons";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { FLEECE_CHAPTERS, type FleeceChapter } from "@/lib/fleece-showcase";
import { cn } from "@/lib/utils";

/** How far the standard clip may drift from Fleece's before it is put right. */
const DRIFT = 0.12;
const CHECKS = ["hook", "story", "frame", "ending"] as const;

function stillWanted(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
}

function Phone({ label, fleece, children }: { label: string; fleece?: boolean; children: React.ReactNode }) {
  return (
    <figure className={cn("relative min-w-0", fleece ? "z-10 w-[55%]" : "w-[43%] opacity-80")}>
      <div className={cn("relative aspect-[9/16] overflow-hidden rounded-[1.1rem] bg-black ring-1 sm:rounded-3xl",
        fleece ? "shadow-[0_24px_70px_-18px] shadow-brand/60 ring-2 ring-brand" : "ring-white/15")}>
        {children}
      </div>
      <figcaption className={cn("mt-2.5 text-center text-xs font-medium", fleece ? "text-white" : "text-white/55")}>{label}</figcaption>
    </figure>
  );
}

/** One video made both ways, playing together: what everybody gets, and what Fleece makes of it. */
function Comparison({ chapter, sound, onSound, onProgress, onEnded }: {
  chapter: FleeceChapter; sound: boolean; onSound: (on: boolean) => void; onProgress: (part: number) => void; onEnded: () => void;
}) {
  const t = useTranslations("tours.fleece");
  const standard = useRef<HTMLVideoElement>(null);
  const fleece = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (stillWanted()) return;
    for (const video of [standard.current, fleece.current]) void video?.play?.()?.catch(() => {});
  }, [chapter.id]);

  const follow = () => {
    const [a, b] = [standard.current, fleece.current];
    if (!a || !b) return;
    if (b.duration) onProgress(b.currentTime / b.duration);
    if (Math.abs(a.currentTime - b.currentTime) > DRIFT && a.readyState >= 2) a.currentTime = b.currentTime;
  };
  const again = () => {
    onEnded();
    for (const video of [standard.current, fleece.current]) {
      if (!video) continue;
      video.currentTime = 0;
      void video.play?.()?.catch(() => {});
    }
  };

  const shared = { muted: true, playsInline: true, preload: "auto" as const, className: "size-full object-cover" };
  return (
    <div className="flex w-full max-w-[25rem] items-center justify-center gap-[2%]">
      <Phone label={t("standard")}>
        <video key={chapter.standard.src} ref={standard} src={chapter.standard.src} poster={chapter.standard.poster} aria-label={t("standard")} {...shared} />
      </Phone>
      <Phone label={t("withFleece")} fleece>
        <video key={chapter.fleece.src} ref={fleece} src={chapter.fleece.src} poster={chapter.fleece.poster} aria-label={t("withFleece")} {...shared} muted={!sound} onTimeUpdate={follow} onEnded={again} />
        <button
          type="button"
          onClick={() => onSound(!sound)}
          aria-pressed={sound}
          aria-label={sound ? t("soundOff") : t("soundOn")}
          className="absolute right-2 top-2 grid size-8 place-items-center rounded-full bg-black/55 text-white backdrop-blur transition-colors hover:bg-black/75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          {sound ? <VolumeIcon className="size-4" /> : <MuteIcon className="size-4" />}
        </button>
        {chapter.checks && (
          <ul className="absolute inset-x-2 bottom-2 space-y-1.5 rounded-2xl bg-black/70 p-2.5 text-[10px] font-medium text-white backdrop-blur-md sm:p-3 sm:text-xs">
            {CHECKS.map((check, index) => (
              <li key={check} className="flex animate-in items-center gap-1.5 fade-in-0 slide-in-from-bottom-2 fill-mode-both motion-reduce:animate-none" style={{ animationDelay: `${500 + index * 650}ms`, animationDuration: "450ms" }}>
                <CheckIcon className="size-3.5 shrink-0 text-brand" aria-hidden />{t(`checks.${check}`)}
              </li>
            ))}
          </ul>
        )}
      </Phone>
    </div>
  );
}

/**
 * The opening of the Fleece tour, shown once to every account that gets it: what the engine does better, on the same
 * videos made both ways. The chapters play one after the other until somebody picks one.
 */
export function FleeceShowcase({ onShowMe, onClose }: { onShowMe: () => void; onClose: () => void }) {
  const t = useTranslations("tours.fleece");
  const [index, setIndex] = useState(0);
  const [part, setPart] = useState(0);
  const [picked, setPicked] = useState(false);
  const [sound, setSound] = useState(false);
  const showMe = useRef<HTMLButtonElement>(null);
  const chapter = FLEECE_CHAPTERS[index];

  const open = (next: number, byHand: boolean) => {
    if (byHand) setPicked(true);
    setPart(0);
    setIndex(next);
  };
  const advance = useCallback(() => {
    setPart(0);
    // Somebody who picked a chapter, or listens to it, keeps it.
    if (!picked && !sound) setIndex((current) => (current + 1) % FLEECE_CHAPTERS.length);
  }, [picked, sound]);

  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) onClose(); }}>
      <DialogContent
        showCloseButton={false}
        className="max-h-[calc(100dvh-1.5rem)] gap-0 overflow-y-auto rounded-3xl p-0 sm:max-w-4xl md:grid-cols-[1fr_1fr] md:overflow-hidden"
        onOpenAutoFocus={(event) => { event.preventDefault(); showMe.current?.focus({ preventScroll: true }); }}
        // A stray click beside it shouldn't spend the only time this is shown.
        onInteractOutside={(event) => event.preventDefault()}
      >
        <div className="relative grid place-items-center overflow-hidden bg-[#0c0a09] px-6 pb-4 pt-6 md:order-2 md:px-7 md:py-9">
          <div aria-hidden className="absolute -right-1/4 top-0 size-[130%] bg-[radial-gradient(circle_at_60%_30%,var(--brand),transparent_58%)] opacity-25" />
          <div className="relative flex w-[72%] justify-center sm:w-[62%] md:w-full">
            <Comparison chapter={chapter} sound={sound} onSound={setSound} onProgress={setPart} onEnded={advance} />
          </div>
        </div>

        <div className="flex flex-col px-6 pb-6 pt-5 md:px-8 md:pb-7 md:pt-9">
          <span className="inline-flex w-fit rounded-full bg-brand/10 px-2.5 py-1 text-[11px] font-medium text-brand">{t("badge")}</span>
          <DialogTitle className="mt-3 text-balance font-display text-2xl font-bold leading-[1.1] tracking-tight md:text-[2.1rem]">{t("intro.title")}</DialogTitle>
          <DialogDescription className="mt-2.5 text-sm text-muted-foreground md:text-[15px]">{t("intro.body")}</DialogDescription>

          <ol className="mt-5 flex-1 md:mt-6">
            {FLEECE_CHAPTERS.map((entry, position) => {
              const active = position === index;
              return (
                <li key={entry.id} className="border-t border-border/70 first:border-t-0">
                  <button
                    type="button"
                    aria-expanded={active}
                    onClick={() => open(position, true)}
                    className="group relative block w-full rounded-md py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span className={cn("text-sm font-semibold transition-colors", active ? "text-foreground" : "text-muted-foreground group-hover:text-foreground")}>{t(`chapters.${entry.id}.title`)}</span>
                    {/* The row opens by its height, so the list doesn't jump. */}
                    <span className={cn("grid transition-[grid-template-rows,opacity] duration-300 ease-out motion-reduce:transition-none", active ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0")}>
                      <span className="overflow-hidden">
                        <span className="block pt-1 text-sm text-muted-foreground">{t(`chapters.${entry.id}.body`)}</span>
                        <span aria-hidden className="mt-2.5 block h-0.5 overflow-hidden rounded-full bg-border">
                          <span className="block h-full origin-left bg-brand transition-transform duration-300 ease-linear motion-reduce:hidden" style={{ transform: `scaleX(${active ? part : 0})` }} />
                        </span>
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>

          <div className="mt-5 flex items-center justify-between gap-3">
            <p className="min-w-0 text-[10px] leading-snug text-muted-foreground/70">{chapter.credit ?? ""}</p>
            <div className="flex shrink-0 items-center gap-2">
              <Button type="button" variant="ghost" className="rounded-full" onClick={onClose}>{t("later")}</Button>
              <Button ref={showMe} type="button" className="rounded-full px-5" onClick={onShowMe}>{t("showMe")}</Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
