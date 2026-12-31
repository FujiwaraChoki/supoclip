"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ClipIcon, MuteIcon, VolumeIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { clock, EPISODES } from "./episodes";

/** A 16:9 picture is just wider than three 9:16 ones: the raw episode is cut into exactly the three clips. */
const PANELS = [0, 1, 2] as const;
const RAW = { width: 1920, height: 1080 } as const;
const PANEL = { width: 608, height: 1080 } as const;
const EDGE = (RAW.width - PANEL.width * PANELS.length) / 2;

type Phase = "whole" | "cutting" | "clips";
const WHOLE_MS = 1700;
const CUT_MS = 750;
const CLIPS_MS = 9000;

/** The episode plays wide, is cut along two lines, and each piece turns over into a finished clip. */
export function CutStage() {
  const t = useTranslations("marketing.footage.stage");
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLDivElement>(null);
  const raw = useRef<HTMLVideoElement>(null);
  const [index, setIndex] = useState(0);
  const [phase, setPhase] = useState<Phase>("whole");
  const [onScreen, setOnScreen] = useState(false);
  const [heard, setHeard] = useState<number | null>(null);
  // Once someone picks an episode or listens, the stage stops moving on by itself.
  const [held, setHeld] = useState(false);
  const episode = EPISODES[index];
  const shown: Phase = reducedMotion ? "clips" : phase;

  useEffect(() => {
    if (!root.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => {
      setOnScreen(entry.isIntersecting);
      if (!entry.isIntersecting) setHeard(null);
    }, { threshold: 0.15 });
    observer.observe(root.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!onScreen || reducedMotion || (phase === "clips" && held)) return;
    const timer = setTimeout(() => {
      if (phase === "whole") setPhase("cutting");
      else if (phase === "cutting") setPhase("clips");
      else {
        setIndex((now) => (now + 1) % EPISODES.length);
        setPhase("whole");
      }
    }, { whole: WHOLE_MS, cutting: CUT_MS, clips: CLIPS_MS }[phase]);
    return () => clearTimeout(timer);
  }, [phase, onScreen, held, reducedMotion, index]);

  // One playing file, drawn as three pieces, so the seams always match.
  useEffect(() => {
    const video = raw.current;
    if (!video || !onScreen || reducedMotion || phase === "clips") return;
    const pieces = [...(root.current?.querySelectorAll("canvas") ?? [])].map((canvas) => canvas.getContext("2d"));
    void video.play()?.catch(() => {});
    let frame = 0;
    const draw = () => {
      if (video.readyState > 1) {
        pieces.forEach((piece, i) => piece?.drawImage(video, EDGE + i * PANEL.width, 0, PANEL.width, PANEL.height, 0, 0, PANEL.width, PANEL.height));
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      video.pause();
    };
  }, [phase, onScreen, reducedMotion, index]);

  useEffect(() => {
    root.current?.querySelectorAll<HTMLVideoElement>("video[data-clip]").forEach((video) => {
      // The extra clips are hidden on phones: leave them unloaded.
      const visible = video.checkVisibility?.() ?? true;
      if (visible && onScreen && !reducedMotion && shown !== "whole") void video.play()?.catch(() => {});
      else video.pause();
    });
  }, [onScreen, shown, reducedMotion, index]);

  const pick = (next: number) => {
    setHeld(true);
    setHeard(null);
    setIndex(next);
    setPhase("whole");
  };

  const listen = (i: number, button: HTMLElement) => {
    const on = heard !== i;
    setHeld(true);
    setHeard(on ? i : null);
    const video = button.querySelector("video");
    if (!on || !video) return;
    // From the start, so the clip opens with its first words.
    video.currentTime = 0;
    void video.play()?.catch(() => {});
  };

  return (
    <div ref={root}>
      <div className="overflow-x-clip py-4 [--h:min(78vw,22rem)] sm:[--h:min(44vw,clamp(21rem,100svh-31rem,36rem))]">
        <div className="relative isolate left-1/2 flex w-max -translate-x-1/2 [perspective:1600px]" data-phase={shown}>
          {PANELS.map((i) => {
            const clip = episode.clips[i];
            const turned = shown === "clips";
            const on = heard === i;
            return (
              <div
                key={i}
                className="relative aspect-[9/16] h-(--h) transition-transform duration-700 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
                style={{ transform: `translateX(${shown === "whole" ? 0 : (i - 1) * 6}%)` }}
              >
                <div
                  className={cn("relative size-full transition-transform duration-[900ms] ease-[cubic-bezier(0.3,0.7,0.2,1)] [transform-style:preserve-3d]", phase === "whole" && "duration-0")}
                  style={{ transform: `rotateY(${turned ? 180 : 0}deg)`, transitionDelay: turned ? `${i * 110}ms` : "0ms" }}
                >
                  <canvas
                    width={PANEL.width}
                    height={PANEL.height}
                    aria-hidden
                    className={cn(
                      "absolute inset-0 size-full bg-cover transition-[border-radius] duration-500 [backface-visibility:hidden]",
                      // Hides the hairline between the pieces while they are still one picture.
                      shown === "whole" && "scale-x-[1.012]",
                      shown !== "whole" ? "rounded-2xl sm:rounded-3xl" : i === 0 ? "rounded-l-2xl sm:rounded-l-3xl" : i === 2 && "rounded-r-2xl sm:rounded-r-3xl",
                    )}
                    style={{ backgroundImage: `url(${episode.still})`, backgroundSize: `${(RAW.width / PANEL.width) * 100}% 100%`, backgroundPosition: `${((EDGE + i * PANEL.width) / (RAW.width - PANEL.width)) * 100}% 0` }}
                  />
                  <button
                    type="button"
                    tabIndex={turned ? 0 : -1}
                    aria-label={t(on ? "mute" : "listen", { title: clip.title })}
                    aria-pressed={on}
                    onClick={(event) => listen(i, event.currentTarget)}
                    className="absolute inset-0 overflow-hidden rounded-2xl bg-black [backface-visibility:hidden] [transform:rotateY(180deg)] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring sm:rounded-3xl"
                  >
                    <video key={clip.id} data-clip src={clip.src} poster={clip.poster} muted={!on} loop playsInline preload={i === 1 ? "auto" : "metadata"} className="size-full object-cover" />
                    <span className="absolute bottom-3 right-3 flex size-10 items-center justify-center rounded-full bg-black/60 text-white">
                      {on ? <VolumeIcon className="size-4.5" /> : <MuteIcon className="size-4.5" />}
                    </span>
                  </button>
                </div>
              </div>
            );
          })}
          {/* Wide screens have room for the episode's other clips: they slide out from behind. */}
          {episode.clips.slice(PANELS.length, PANELS.length + 2).map((clip, i) => (
            <div
              key={clip.id}
              className={cn("absolute inset-y-0 -z-10 aspect-[9/16] transition-[transform,opacity] duration-1000 ease-[cubic-bezier(0.2,0.8,0.2,1)] max-lg:hidden", i ? "left-0" : "right-0", shown === "clips" ? "delay-500" : "opacity-0 duration-300")}
              style={{ transform: `translateX(${(i ? -1 : 1) * (shown === "clips" ? 112 : 0)}%)` }}
            >
              <video data-clip src={clip.src} poster={clip.poster} muted loop playsInline preload="none" aria-hidden tabIndex={-1} className="size-full rounded-3xl bg-black object-cover" />
            </div>
          ))}
          {/* The scissors from the logo run down both seams. */}
          {shown === "cutting" && [1, 2].map((seam) => (
            <span key={seam} aria-hidden className="absolute inset-y-0 z-10 w-px" style={{ left: `${(seam / PANELS.length) * 100}%` }}>
              <span className="absolute inset-0 origin-top animate-[landing-cut_600ms_cubic-bezier(0.5,0,0.3,1)_both] bg-white" />
              <span className="absolute left-0 -ml-4 -mt-4 flex size-8 animate-[landing-cut-tip_600ms_cubic-bezier(0.5,0,0.3,1)_both] items-center justify-center rounded-full bg-white text-black"><ClipIcon className="size-4 rotate-90" /></span>
            </span>
          ))}
        </div>
        <video ref={raw} key={episode.id} src={episode.raw} muted loop playsInline preload="auto" aria-hidden tabIndex={-1} className="pointer-events-none absolute size-px opacity-0" />
      </div>

      <div role="group" aria-label={t("pick")} className="mx-auto mt-3 flex max-w-4xl gap-2 overflow-x-auto px-5 pb-1 [scrollbar-width:none] sm:px-0 lg:justify-center">
        {EPISODES.map(({ id, name, still, seconds, clips }, i) => (
          <button
            key={id}
            type="button"
            aria-pressed={i === index}
            onClick={() => pick(i)}
            className={cn("flex shrink-0 items-center gap-3 rounded-2xl p-1.5 pr-4 text-left transition-colors", i === index ? "bg-foreground text-background" : "hover:bg-muted")}
          >
            {/* eslint-disable-next-line @next/next/no-img-element -- small still */}
            <img src={still} alt="" loading="lazy" className="aspect-video h-10 rounded-xl object-cover" />
            <span>
              <span lang="en" className="block text-sm font-medium">{name}</span>
              <span className={cn("block text-xs tabular-nums", i === index ? "opacity-70" : "text-muted-foreground")}>{t("count", { time: clock(seconds), count: clips.length })}</span>
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
