"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { MuteIcon, PauseIcon, PlayIcon, VolumeIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { ANATOMY, clock, EDIT_KINDS } from "./episodes";
import { Heading, SECTION } from "./kit";

/** One finished clip with every edit SupoClip made to it laid out in time: each one is a button to that moment. */
export function Anatomy() {
  const t = useTranslations("marketing.footage.anatomy");
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [near, setNear] = useState(false);
  const [onScreen, setOnScreen] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(true);
  const [time, setTime] = useState(0);
  const { clip, edits, seconds } = ANATOMY;

  useEffect(() => {
    if (!video.current || !root.current || typeof IntersectionObserver === "undefined") return;
    const loader = new IntersectionObserver(([entry]) => entry.isIntersecting && setNear(true), { rootMargin: "600px" });
    const player = new IntersectionObserver(([entry]) => setOnScreen(entry.isIntersecting), { threshold: 0.4 });
    loader.observe(root.current);
    player.observe(video.current);
    return () => {
      loader.disconnect();
      player.disconnect();
    };
  }, []);

  useEffect(() => {
    if (!onScreen) video.current?.pause();
    else if (near && !reducedMotion) void video.current?.play()?.catch(() => {});
  }, [onScreen, near, reducedMotion]);

  useEffect(() => {
    if (!playing) return;
    let frame = requestAnimationFrame(function tick() {
      setTime(video.current?.currentTime ?? 0);
      frame = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  const go = (at: number) => {
    if (!video.current) return;
    video.current.currentTime = at;
    setTime(at);
    void video.current.play()?.catch(() => {});
  };
  const toggle = () => {
    if (video.current?.paused) void video.current.play()?.catch(() => {});
    else video.current?.pause();
  };
  const isNow = ({ from, to }: { from: number; to: number }) => time >= from && time < to;

  return (
    <section ref={root} id="how-it-works" className={cn(SECTION, "dark scroll-mt-8 bg-background text-foreground")}>
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-x-20 gap-y-10 lg:grid-cols-[minmax(0,1fr)_auto] lg:grid-rows-[1fr_auto_1fr]">
        <Heading title={t("title")} body={t("body", { before: ANATOMY.sourceSeconds, after: Math.floor(seconds) })} className="lg:self-end" />
        <div className="min-w-0 max-lg:order-1 lg:row-start-2">
          <div>
            {EDIT_KINDS.map((kind) => {
              const row = edits.filter((edit) => edit.kind === kind);
              const on = row.some(isNow);
              return (
                <div key={kind} className="grid grid-cols-[6.5rem_minmax(0,1fr)] items-center gap-4 border-t py-3 sm:grid-cols-[9rem_minmax(0,1fr)]">
                  <span className={cn("text-sm font-medium transition-colors duration-300", on ? "text-foreground" : "text-muted-foreground")}>{t(`kinds.${kind}`)}</span>
                  <div className="relative h-9">
                    {row.map((edit) => (
                      <button
                        key={edit.from}
                        type="button"
                        onClick={() => go(edit.from)}
                        aria-label={t("jump", { edit: t(`kinds.${kind}`), time: clock(edit.from) })}
                        title={edit.text}
                        className={cn("@container absolute inset-y-0 min-w-2 overflow-hidden rounded-md text-left text-xs transition-colors duration-300", edit.still ? cn("bg-[length:auto_100%] transition-opacity hover:opacity-100", isNow(edit) ? "opacity-100" : "opacity-40") : isNow(edit) ? "bg-foreground text-background" : "bg-muted text-muted-foreground hover:bg-accent hover:text-foreground")}
                        style={{ backgroundImage: edit.still && `url(${edit.still})`, left: `${(edit.from / seconds) * 100}%`, width: `calc(${((edit.to - edit.from) / seconds) * 100}% - 2px)` }}
                      >
                        {kind === "title" && <span lang="en" className="block truncate px-2 @max-[3.5rem]:hidden">{edit.text}</span>}
                        {/* One bar per word: the words themselves are in the clip. */}
                        {kind === "caption" && <span className="flex gap-1 px-2">{edit.text?.split(" ").map((word, i) => <span key={i} className="h-1 min-w-0 rounded-full bg-current opacity-60" style={{ flexGrow: word.length }} />)}</span>}
                      </button>
                    ))}
                    <span aria-hidden className="pointer-events-none absolute -inset-y-3 w-px bg-foreground" style={{ left: `${(time / seconds) * 100}%` }} />
                  </div>
                </div>
              );
            })}
            <div className="grid grid-cols-[6.5rem_minmax(0,1fr)] items-center gap-4 border-t pt-4 sm:grid-cols-[9rem_minmax(0,1fr)]">
              <span className="flex gap-1">
                <button type="button" onClick={toggle} aria-label={t(playing ? "pause" : "play")} className="flex size-10 items-center justify-center rounded-full bg-foreground text-background">
                  {playing ? <PauseIcon className="size-4" /> : <PlayIcon className="ml-0.5 size-4" />}
                </button>
                <button type="button" onClick={() => setMuted((now) => !now)} aria-pressed={!muted} aria-label={t("sound")} className="flex size-10 items-center justify-center rounded-full hover:bg-muted">
                  {muted ? <MuteIcon className="size-4" /> : <VolumeIcon className="size-4" />}
                </button>
              </span>
              <span className="text-sm tabular-nums text-muted-foreground">{clock(time)} / {clock(seconds)}</span>
            </div>
          </div>
          <p className="mt-8 max-w-[60ch] text-sm leading-relaxed text-pretty text-muted-foreground">{t("engine")}</p>
        </div>
        <div className="max-lg:mx-auto lg:col-start-2 lg:row-span-3 lg:row-start-1 lg:self-center">
          <video
            ref={video}
            src={near ? clip.src : undefined}
            poster={clip.poster}
            muted={muted}
            loop
            playsInline
            preload="metadata"
            aria-label={clip.title}
            onClick={toggle}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            className="aspect-[9/16] h-[min(76vh,42rem)] cursor-pointer rounded-3xl bg-black object-cover max-sm:h-[min(70vh,34rem)]"
          />
        </div>
      </div>
    </section>
  );
}
