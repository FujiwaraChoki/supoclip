"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AnimatePresence, motion, useInView, useMotionValue, useMotionValueEvent, useTransform, type MotionValue } from "motion/react";
import {
  CheckIcon, EyeIcon, LiveIcon, PauseIcon, PlayIcon, RepeatIcon, SparklesIcon, TicketIcon,
} from "@/components/icons";

import { VIDEO_SOURCE_LABELS, VideoSourceIcon } from "@/components/video-source-icon";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { Reveal } from "./reveal";

/*
 * A stream being clipped while it is live, drawn at CANVAS_W × CANVAS_H and
 * scaled to fit. One clock drives it: the timeline scrolls towards the live
 * edge, each moment is found a little behind it, and its 9:16 clip pops out
 * and drops into the row below. Every position is a function of the clock,
 * so the loop never resets and a paused or reduced-motion frame is a still.
 */

const CANVAS_W = 560;
const CANVAS_H = 620;

// An interview (CC BY 3.0, see public/clips/articles/sources.json) standing in for the stream.
const STREAM_FRAME = "/clips/articles/ton-source.jpg";

const PLAYER = { x: 24, y: 24, w: 512, h: 288 };
const TRACK = { x: 24, y: 330, w: 512, h: 72 };
const TRAY_Y = 426;
const CARD_W = 96;
const CARD_H = 171;
const CARD_GAP = 12;
const SLOT0_X = PLAYER.x + PLAYER.w - CARD_W;
const VISIBLE_CARDS = 4;

// Timeline: bars of audio, PITCH px apart, scrolling SPEED bars a second. The
// right edge is the live edge; VISIBLE bars fit between it and the left edge.
const PITCH = 8;
const BAR_W = 5;
const VISIBLE = 60;
const SPEED = 4;
const BARS_X = TRACK.x + 16;
const BARS_TOP = 34;
const BARS_H = 28;
// One moment every CYCLE bars; the pattern repeats every PERIOD bars (three moments).
const CYCLE = 20;
const MOMENTS = [
  { start: 3, len: 7, score: 94, duration: "0:42", poster: "/clips/articles/ton-1.jpg", position: "50% 50%" },
  { start: 7, len: 6, score: 88, duration: "0:37", poster: "/clips/articles/ton-2.jpg", position: "50% 50%" },
  // A third cut, framed on the speaker from the stream itself.
  { start: 4, len: 8, score: 91, duration: "0:51", poster: STREAM_FRAME, position: "27% 50%" },
] as const;
const PERIOD = CYCLE * MOMENTS.length;
// A moment is found once its end is this many bars behind the live edge.
const LAG = 5;

// Per clip, in seconds after it is found.
const FILL = 0.45;
const FLY_START = 0.3;
const FLY = 1;
const SHIFT_START = 0.6;
const SHIFT = 0.65;
const FLASH = 1.8;

const STREAM_STARTED = 1 * 3600 + 36 * 60 + 12;
const VIEWERS = 12480;

function clamp01(x: number) {
  return Math.min(1, Math.max(0, x));
}

function easeInOut(x: number) {
  return x < 0.5 ? 4 * x * x * x : 1 - (-2 * x + 2) ** 3 / 2;
}

function easeOutBack(x: number) {
  const c1 = 1.5;
  return 1 + (c1 + 1) * (x - 1) ** 3 + c1 * (x - 1) ** 2;
}

function momentOf(m: number) {
  return MOMENTS[m % MOMENTS.length];
}

/** Clock time at which moment `m` (0, 1, 2, …) is found. */
function foundAt(m: number) {
  const moment = momentOf(m);
  return (m * CYCLE + moment.start + moment.len + LAG - VISIBLE) / SPEED;
}

/** The newest moment found by `t`. */
function latestFound(t: number) {
  let m = Math.max(0, Math.floor((SPEED * t + VISIBLE - LAG) / CYCLE) + 1);
  while (m > 0 && foundAt(m) > t) m--;
  return m;
}

// Begin just before a moment is found, with the row already holding clips.
const START = foundAt(7) - 1.6;
// Reduced motion: the moment after a clip has landed.
const STILL = foundAt(7) + FLY_START + FLY + 0.3;

const BAR_HEIGHTS = Array.from({ length: PERIOD }, (_, i) => {
  const offset = i % CYCLE;
  const moment = MOMENTS[Math.floor(i / CYCLE)];
  const base = 0.2 + 0.5 * Math.abs(Math.sin(i * 1.91) * Math.cos(i * 0.53 + 1));
  const loud = offset >= moment.start && offset < moment.start + moment.len;
  return Math.round(Math.min(1, loud ? base + 0.42 : base) * 100);
});
// Enough bars to scroll a whole PERIOD and still fill the view.
const STRIP_BARS = PERIOD + VISIBLE + 2;

/** Where clip `m` is at `t`: flying out of the timeline, then in the row, moving left as newer clips land. */
function clipPose(m: number, t: number) {
  const f = foundAt(m);
  const u = clamp01((t - f - FLY_START) / FLY);
  if (u < 1) {
    const moment = momentOf(m);
    const fromX = BARS_X + (VISIBLE - LAG - moment.len / 2 - SPEED * FLY_START) * PITCH;
    const fromY = TRACK.y + BARS_TOP + BARS_H / 2;
    const toX = SLOT0_X + CARD_W / 2;
    const toY = TRAY_Y + CARD_H / 2;
    const ctrlX = (fromX + toX) / 2;
    const ctrlY = 170;
    const p = easeInOut(u);
    const cx = (1 - p) ** 2 * fromX + 2 * (1 - p) * p * ctrlX + p ** 2 * toX;
    const cy = (1 - p) ** 2 * fromY + 2 * (1 - p) * p * ctrlY + p ** 2 * toY;
    return {
      x: cx - CARD_W / 2,
      y: cy - CARD_H / 2,
      scale: 0.16 + 0.84 * easeOutBack(u),
      rotate: -9 * Math.sin(Math.PI * u),
      opacity: clamp01(u / 0.08),
    };
  }
  let slot = 0;
  for (let j = m + 1; j <= m + VISIBLE_CARDS + 1; j++) {
    slot += easeInOut(clamp01((t - foundAt(j) - SHIFT_START) / SHIFT));
  }
  const leaving = clamp01(slot - (VISIBLE_CARDS - 1));
  return {
    x: SLOT0_X - slot * (CARD_W + CARD_GAP),
    y: TRAY_Y,
    scale: 1 - 0.12 * leaving,
    rotate: 0,
    opacity: 1 - clamp01(leaving / 0.7),
  };
}

function streamClock(seconds: number) {
  const hours = Math.floor(seconds / 3600);
  const minutes = String(Math.floor((seconds % 3600) / 60)).padStart(2, "0");
  return `${hours}:${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function frameAt(t: number) {
  const latest = latestFound(t);
  const landed = t >= foundAt(latest) + FLY_START + FLY ? latest : latest - 1;
  const beat = Math.floor(t / 1.5);
  return {
    latest,
    clips: landed + 1,
    flash: t - foundAt(latest) < FLASH,
    clock: STREAM_STARTED + Math.floor(t),
    viewers: VIEWERS + Math.round(90 * Math.sin(beat / 2.3) + 25 * Math.sin(beat * 1.7)),
  };
}
type Frame = ReturnType<typeof frameAt>;

function useCanvasScale(ref: React.RefObject<HTMLDivElement | null>) {
  const [scale, setScale] = useState(1);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => setScale(el.clientWidth / CANVAS_W);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);
  return scale;
}

/** A number that rolls up when it changes. */
function Rolling({ value, className }: { value: string; className?: string }) {
  return (
    <span className={cn("relative inline-flex overflow-hidden", className)}>
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.span
          key={value}
          initial={{ y: "70%", opacity: 0 }}
          animate={{ y: 0, opacity: 1 }}
          exit={{ y: "-70%", opacity: 0 }}
          transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
          className="inline-block tabular-nums"
        >
          {value}
        </motion.span>
      </AnimatePresence>
    </span>
  );
}

function Equalizer({ playing }: { playing: boolean }) {
  return (
    <span className="flex h-3 items-end gap-[2px]" aria-hidden>
      {[0, 1, 2, 3].map((i) => (
        <motion.span
          key={i}
          className="h-full w-[2px] origin-bottom rounded-full bg-brand"
          initial={{ scaleY: 0.5 }}
          animate={playing ? { scaleY: [0.35, 1, 0.5, 0.85, 0.35] } : { scaleY: [0.5, 0.9, 0.6, 0.75][i] }}
          transition={playing ? { duration: 1.1, delay: i * 0.14, repeat: Infinity, ease: "easeInOut" } : { duration: 0.2 }}
        />
      ))}
    </span>
  );
}

function StreamPlayer({ time, frame, playing }: { time: MotionValue<number>; frame: Frame; playing: boolean }) {
  const t = useTranslations("marketing.live.stage");
  const locale = useLocale();
  // A slow push-in, so the still reads as a stream that is playing.
  const zoom = useTransform(time, (s) => 1.06 + 0.035 * Math.sin(s * 0.21));
  return (
    <div
      className="absolute overflow-hidden rounded-[18px] bg-black shadow-[0_24px_60px_-28px_rgb(28_25_23/0.55)] ring-1 ring-black/10"
      style={{ left: PLAYER.x, top: PLAYER.y, width: PLAYER.w, height: PLAYER.h }}
    >
      <motion.img src={STREAM_FRAME} alt="" className="size-full object-cover" style={{ scale: zoom }} />
      <div className="absolute inset-0 bg-gradient-to-b from-black/45 via-transparent to-black/60" />

      <div className="absolute left-3.5 top-3.5 flex items-center gap-1.5">
        <span className="flex items-center gap-1.5 rounded-md bg-red-600 px-2 py-[3px] text-[11px] font-bold uppercase tracking-wider text-white">
          <span className="relative flex size-1.5">
            {playing && <span className="absolute inline-flex size-full animate-ping rounded-full bg-white opacity-75" />}
            <span className="relative inline-flex size-1.5 rounded-full bg-white" />
          </span>
          {t("live")}
        </span>
        <span className="rounded-md bg-black/55 px-2 py-[3px] font-mono text-[11px] tabular-nums text-white backdrop-blur-sm">
          {streamClock(frame.clock)}
        </span>
      </div>

      <span className="absolute right-3.5 top-3.5 flex items-center gap-1.5 rounded-md bg-black/55 px-2 py-[3px] text-[11px] font-medium text-white backdrop-blur-sm">
        <EyeIcon className="size-3.5" />
        <Rolling value={new Intl.NumberFormat(locale).format(frame.viewers)} />
      </span>

      <div className="absolute bottom-3.5 left-3.5 flex items-center gap-2 text-white">
        <span className="flex size-7 items-center justify-center rounded-full bg-[#9146ff] ring-2 ring-white/80">
          <VideoSourceIcon source="twitch" className="size-3.5" aria-hidden />
        </span>
        <span className="leading-tight">
          <span className="block text-[12px] font-semibold">yourchannel</span>
          <span className="block text-[10px] text-white/70">{VIDEO_SOURCE_LABELS.twitch}</span>
        </span>
      </div>

      {/* Both states share one cell and crossfade, so the swap never shifts or overflows. */}
      <div className="absolute bottom-3.5 right-3.5 grid justify-items-end">
        {([false, true] as const).map((found) => (
          <motion.span
            key={String(found)}
            initial={false}
            animate={frame.flash === found ? { opacity: 1, y: 0, scale: 1 } : { opacity: 0, y: found ? 6 : -6, scale: 0.96 }}
            transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
            className={cn(
              "flex items-center gap-1.5 rounded-full py-1 pl-2 pr-2.5 text-[11px] font-semibold shadow-lg [grid-area:1/1]",
              found ? "bg-brand text-brand-foreground" : "bg-white/90 text-stone-900 backdrop-blur-sm",
            )}
          >
            {found ? <CheckIcon className="size-3.5" /> : <Equalizer playing={playing} />}
            {found ? t("found") : t("finding")}
          </motion.span>
        ))}
      </div>
    </div>
  );
}

/** One moment on the strip: brand bars sweeping in once it is found, and its score above. */
function Moment({ cycle, time }: { cycle: number; time: MotionValue<number> }) {
  const moment = momentOf(cycle);
  const first = cycle * CYCLE + moment.start;
  // The strip wraps every PERIOD bars, so the same element stands for a later moment each lap.
  const fill = useTransform(time, (t) => {
    const lap = Math.floor((SPEED * t) / PERIOD);
    return clamp01((t - foundAt(lap * MOMENTS.length + cycle)) / FILL);
  });
  const clipPath = useTransform(fill, (v) => `inset(0 ${Math.round((1 - v) * 1000) / 10}% 0 0)`);
  const tagScale = useTransform(fill, (v) => 0.7 + 0.3 * easeOutBack(v));
  return (
    <div className="absolute inset-y-0" style={{ left: first * PITCH - 4, width: moment.len * PITCH + 5 }}>
      <motion.div className="absolute inset-x-0 rounded-md bg-brand/12 ring-1 ring-brand/35" style={{ top: BARS_TOP - 4, height: BARS_H + 8, opacity: fill }} />
      <motion.div className="absolute inset-x-0 flex items-end gap-[3px] px-1" style={{ top: BARS_TOP, height: BARS_H, clipPath }}>
        {Array.from({ length: moment.len }, (_, i) => (
          <span key={i} className="shrink-0 rounded-full bg-brand" style={{ width: BAR_W, height: `${BAR_HEIGHTS[(first + i) % PERIOD]}%` }} />
        ))}
      </motion.div>
      <motion.span
        className="absolute left-1/2 top-2 flex -translate-x-1/2 items-center gap-1 whitespace-nowrap rounded-full bg-foreground px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-background shadow-sm"
        style={{ opacity: fill, scale: tagScale }}
      >
        <SparklesIcon className="size-2.5" />
        {moment.score}
      </motion.span>
    </div>
  );
}

function Timeline({ time, playing }: { time: MotionValue<number>; playing: boolean }) {
  const t = useTranslations("marketing.live.stage");
  const x = useTransform(time, (s) => -((SPEED * s) % PERIOD) * PITCH);
  return (
    <div
      className="absolute rounded-2xl border bg-background shadow-[0_20px_50px_-30px_rgb(28_25_23/0.35)]"
      style={{ left: TRACK.x, top: TRACK.y, width: TRACK.w, height: TRACK.h }}
    >
      <div
        className="absolute inset-y-0 overflow-hidden [mask-image:linear-gradient(to_right,transparent,black_48px)]"
        style={{ left: BARS_X - TRACK.x, width: VISIBLE * PITCH }}
      >
        {/* The newest seconds, still being listened to */}
        <div
          className="absolute right-0 overflow-hidden rounded-l-md bg-gradient-to-r from-transparent to-brand/10"
          style={{ top: BARS_TOP - 4, height: BARS_H + 8, width: (LAG + 6) * PITCH }}
        >
          {playing && (
            <motion.span
              className="absolute inset-y-0 w-6 bg-gradient-to-r from-transparent via-brand/25 to-transparent"
              initial={{ left: "-30%" }}
              animate={{ left: ["-30%", "100%"] }}
              transition={{ duration: 1.4, repeat: Infinity, ease: "easeInOut", repeatDelay: 0.2 }}
            />
          )}
        </div>
        <motion.div className="absolute inset-y-0 left-0" style={{ x, width: STRIP_BARS * PITCH }}>
          <div className="absolute inset-x-0 flex items-end gap-[3px]" style={{ top: BARS_TOP, height: BARS_H }}>
            {Array.from({ length: STRIP_BARS }, (_, i) => (
              <span key={i} className="shrink-0 rounded-full bg-foreground/15" style={{ width: BAR_W, height: `${BAR_HEIGHTS[i % PERIOD]}%` }} />
            ))}
          </div>
          {Array.from({ length: Math.ceil(STRIP_BARS / CYCLE) }, (_, cycle) => (
            <Moment key={cycle} cycle={cycle} time={time} />
          ))}
        </motion.div>
      </div>

      {/* The live edge */}
      <div className="absolute" style={{ left: BARS_X - TRACK.x + VISIBLE * PITCH, top: BARS_TOP - 8, height: BARS_H + 14 }}>
        <span className="absolute inset-y-0 -left-px w-0.5 rounded-full bg-red-500" />
        <span className="absolute -left-[5px] -top-[3px] flex size-2.5">
          {playing && <span className="absolute inline-flex size-full animate-ping rounded-full bg-red-500 opacity-60" />}
          <span className="relative inline-flex size-2.5 rounded-full bg-red-500 ring-2 ring-background" />
        </span>
      </div>
      <span className="absolute right-3 top-2 text-[10px] font-bold uppercase tracking-wider text-red-500">{t("live")}</span>
    </div>
  );
}

function StreamClip({ m, time, newest }: { m: number; time: MotionValue<number>; newest: boolean }) {
  const moment = momentOf(m);
  const x = useTransform(time, (t) => clipPose(m, t).x);
  const y = useTransform(time, (t) => clipPose(m, t).y);
  const scale = useTransform(time, (t) => clipPose(m, t).scale);
  const rotate = useTransform(time, (t) => clipPose(m, t).rotate);
  const opacity = useTransform(time, (t) => clipPose(m, t).opacity);
  // The newest clip glows as it lands, then settles into the row.
  const glow = useTransform(time, (t) => clamp01(1 - (t - foundAt(m) - FLY_START - FLY) / 1.8));
  return (
    <motion.div
      className="absolute left-0 top-0 will-change-transform"
      style={{ x, y, scale, rotate, opacity, width: CARD_W, height: CARD_H, zIndex: newest ? 20 : 10 }}
    >
      <div className="relative size-full overflow-hidden rounded-[14px] bg-black shadow-[0_14px_30px_-12px_rgb(28_25_23/0.55)] ring-1 ring-black/10">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={moment.poster} alt="" className="size-full object-cover" style={{ objectPosition: moment.position }} />
        <div className="absolute inset-0 bg-gradient-to-t from-black/65 via-transparent to-black/20" />
        <span className="absolute right-1.5 top-1.5 flex items-center gap-0.5 rounded-full bg-black/55 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-white backdrop-blur-sm">
          <SparklesIcon className="size-2.5" />
          {moment.score}
        </span>
        <span className="absolute bottom-1.5 left-1.5 rounded bg-black/60 px-1 py-px text-[10px] font-medium tabular-nums text-white">
          {moment.duration}
        </span>
      </div>
      {newest && <motion.span className="pointer-events-none absolute -inset-1 rounded-[17px] ring-2 ring-brand" style={{ opacity: glow }} />}
    </motion.div>
  );
}

/** The stage: a stream, its timeline with the live edge, and the clips made from it so far. */
export function LiveClipStage() {
  const t = useTranslations("marketing.live.stage");
  const reduceMotion = usePrefersReducedMotion();
  const wrapRef = useRef<HTMLDivElement>(null);
  const scale = useCanvasScale(wrapRef);
  const inView = useInView(wrapRef, { amount: 0.3 });
  const [userPaused, setUserPaused] = useState(false);
  const time = useMotionValue(START);
  const [frame, setFrame] = useState<Frame>(() => frameAt(START));
  const frameKey = useRef(JSON.stringify(frame));
  const playing = inView && !userPaused && !reduceMotion;

  useMotionValueEvent(time, "change", (s) => {
    const next = frameAt(s);
    const key = JSON.stringify(next);
    if (key !== frameKey.current) {
      frameKey.current = key;
      setFrame(next);
    }
  });

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      time.set(time.get() + Math.min(now - last, 100) / 1000);
      last = now;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, time]);

  // Reduced motion: hold a still with a clip that has just landed.
  useEffect(() => {
    if (reduceMotion) time.set(STILL);
  }, [reduceMotion, time]);

  const clips = Array.from({ length: VISIBLE_CARDS + 1 }, (_, i) => frame.latest - VISIBLE_CARDS + i).filter((m) => m >= 0);

  return (
    <div className="relative overflow-hidden rounded-[28px] border bg-canvas">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 opacity-[0.06] [background-image:radial-gradient(circle_at_1px_1px,currentColor_1px,transparent_0)] [background-size:22px_22px] [mask-image:radial-gradient(ellipse_at_center,black,transparent_75%)]"
      />
      <div ref={wrapRef} className="relative w-full" style={{ aspectRatio: `${CANVAS_W} / ${CANVAS_H}` }}>
        <div
          inert
          aria-hidden
          className="absolute left-0 top-0 origin-top-left select-none text-foreground"
          style={{ width: CANVAS_W, height: CANVAS_H, transform: `scale(${scale})` }}
        >
          <StreamPlayer time={time} frame={frame} playing={playing} />
          <Timeline time={time} playing={playing} />

          <div className="absolute" style={{ left: PLAYER.x, top: TRAY_Y, width: CARD_W - 16 }}>
            <p className="text-[11px] font-medium leading-snug text-muted-foreground">{t("clipsSoFar")}</p>
            <Rolling value={String(frame.clips)} className="mt-1 font-display text-[44px] font-bold leading-none tracking-tight" />
          </div>
          {clips.map((m) => (
            <StreamClip key={m} m={m} time={time} newest={m === frame.latest} />
          ))}
        </div>
      </div>

      <button
        type="button"
        onClick={() => setUserPaused((paused) => !paused)}
        disabled={reduceMotion}
        aria-label={playing ? t("pause") : t("play")}
        className="absolute bottom-3 left-3 flex size-9 items-center justify-center rounded-full border bg-background/90 text-foreground shadow-sm backdrop-blur transition-colors hover:bg-muted disabled:opacity-40 sm:bottom-5 sm:left-5"
      >
        {playing ? <PauseIcon className="size-4" /> : <PlayIcon className="ml-0.5 size-4" />}
      </button>
    </div>
  );
}

export function LiveClippingSection() {
  const t = useTranslations("marketing.live");
  const tCommon = useTranslations("common");
  const points = [
    { key: "newest", icon: LiveIcon },
    { key: "follow", icon: RepeatIcon },
    { key: "platforms", icon: null },
    { key: "plan", icon: TicketIcon },
  ] as const;

  return (
    <section id="live" className="scroll-mt-24 py-24 md:py-32">
      <div className="mx-auto max-w-6xl px-6">
        <div className="grid gap-12 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] lg:items-center lg:gap-16">
          <Reveal>
            <p className="mb-3 flex items-center gap-2 text-sm font-medium text-muted-foreground">
              <span className="relative flex size-1.5">
                <span className="absolute inline-flex size-full rounded-full bg-red-500 opacity-60 motion-safe:animate-ping" />
                <span className="relative inline-flex size-1.5 rounded-full bg-red-500" />
              </span>
              {t("eyebrow")}
            </p>
            <h2 className="font-display text-4xl font-bold leading-[1.05] tracking-tight text-balance sm:text-5xl lg:text-[3.25rem]">
              {t("title")}
            </h2>
            <p className="mt-5 max-w-md text-base leading-relaxed text-muted-foreground text-pretty">{t("body")}</p>

            <ul className="mt-8 divide-y rounded-2xl border">
              {points.map(({ key, icon: Icon }) => (
                <li key={key} className="flex items-start gap-3 px-4 py-3.5 text-sm">
                  {Icon ? (
                    <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                  ) : (
                    <span className="mt-0.5 flex shrink-0 items-center gap-1 text-muted-foreground">
                      {(["youtube", "twitch", "kick"] as const).map((source) => (
                        <VideoSourceIcon key={source} source={source} href={null} className="size-4 text-xs" aria-hidden />
                      ))}
                    </span>
                  )}
                  <span className="text-pretty">{t(`points.${key}`, { plan: tCommon("plans.scale") })}</span>
                </li>
              ))}
            </ul>
          </Reveal>

          <Reveal delay={0.1} className="min-w-0 lg:order-first">
            <LiveClipStage />
          </Reveal>
        </div>
      </div>
    </section>
  );
}
