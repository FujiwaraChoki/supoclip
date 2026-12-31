"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ClipIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { cn } from "@/lib/utils";
import { EPISODES, still } from "./episodes";
import { DISPLAY } from "./kit";
import { useOnScreen } from "./use-on-screen";

const MORE = ["gaming", "part", "burned", "broll", "teams", "zip"] as const;
const SHOT_MS = 2000;
const GLIDE = "transition-all duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none";

/** Three shots, moved in their frame so the face is somewhere else in each; `face` is its place from the left, in percent. */
const SHOTS = [
  { still: EPISODES[0].still, shift: 14, face: 60 },
  { still: EPISODES[2].still, shift: -14, face: 26 },
  { still: EPISODES[1].still, shift: 4, face: 47 },
];

const LANGUAGES = [
  ["English", "Español", "日本語", "Português"],
  ["हिन्दी", "Deutsch", "العربية", "Français"],
  ["한국어", "Italiano", "Türkçe", "Русский"],
  ["Bahasa", "中文", "Polski", "Tiếng Việt"],
  ["Svenska", "ไทย", "Ελληνικά", "Nederlands"],
];

const WAVE = Array.from({ length: 34 }, (_, i) => 0.18 + 0.75 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.6)));
const BLEEP = { from: 13, to: 22 };

function Tile({ title, className, children }: { title: string; className?: string; children: ReactNode }) {
  return (
    <li className={cn("flex h-72 flex-col overflow-hidden rounded-3xl bg-muted sm:h-[23rem]", className)}>
      <h3 className={cn(DISPLAY, "p-5 pb-4 text-base leading-tight wrap-anywhere hyphens-auto sm:p-6 sm:pb-5 sm:text-xl")}>{title}</h3>
      <div aria-hidden className="relative min-h-0 flex-1">{children}</div>
    </li>
  );
}

const Picture = ({ src, className }: { src: string; className?: string }) => (
  // eslint-disable-next-line @next/next/no-img-element
  <img src={src} alt="" loading="lazy" className={cn("size-full object-cover", className)} />
);

/** What has no section of its own: a picture each, then the names of the rest. */
export function Tiles() {
  const t = useTranslations("marketing.footage.rest");
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLUListElement>(null);
  const onScreen = useOnScreen(root, 0.1);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!onScreen || reducedMotion) return;
    const timer = setInterval(() => setTick((now) => now + 1), SHOT_MS);
    return () => clearInterval(timer);
  }, [onScreen, reducedMotion]);

  const shot = tick % SHOTS.length;
  const spoken = tick % (LANGUAGES.length * 2);

  return (
    <>
      <ul ref={root} className="mt-10 grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
        <Tile title={t("items.speaker")} className="col-span-2">
          <div className="absolute inset-x-5 bottom-0 top-0 overflow-hidden rounded-t-2xl bg-black sm:inset-x-6">
            {SHOTS.map(({ still: src, shift }, i) => (
              <span key={src} className={cn("absolute inset-0", i !== shot && "opacity-0")} style={{ transform: `translateX(${shift}%) scale(1.3)` }}><Picture src={src} /></span>
            ))}
            {/* Everything but the crop is dimmed by its own shadow. */}
            <span className={cn("absolute inset-y-3 aspect-[9/16] -translate-x-1/2 rounded-xl shadow-[0_0_0_60rem_rgb(0_0_0/0.62)] ring-2 ring-white", GLIDE)} style={{ left: `${SHOTS[shot].face}%` }} />
          </div>
        </Tile>

        <Tile title={t("items.languages")}>
          <div className={cn(DISPLAY, "absolute inset-0 flex flex-col justify-between overflow-hidden pb-6 text-2xl leading-none sm:text-[1.75rem]")}>
            {LANGUAGES.map((row, i) => (
              <span key={row[0]} className={cn("flex w-max gap-5", GLIDE, "duration-[2000ms] ease-linear")} style={{ transform: `translateX(${-(i % 2 ? 26 : 8) + (i % 2 ? 1 : -1) * (tick % 6) * 2.5}%)` }}>
                {row.map((name, j) => <bdi key={name} className={cn("transition-colors duration-700", (i * 2 + 1) % (LANGUAGES.length * 2) === spoken && j === 1 || i * 2 === spoken && j === 2 ? "text-foreground" : "text-foreground/20")}>{name}</bdi>)}
              </span>
            ))}
          </div>
        </Tile>

        <Tile title={t("items.stacked")}>
          <div className="absolute inset-x-5 bottom-0 top-0 mx-auto flex max-w-52 flex-col gap-1 overflow-hidden rounded-t-2xl sm:inset-x-6">
            {["octopus-1", "octopus-3"].map((id) => <span key={id} className="min-h-0 flex-1 overflow-hidden bg-black"><Picture src={still(id)} className="object-[50%_32%]" /></span>)}
          </div>
        </Tile>

        <Tile title={t("items.score")}>
          {[{ id: "mars-3", score: 81 }, { id: "octopus-3", score: 88 }, { id: "space-2", score: 94 }].map(({ id, score }, i) => (
            <span key={id} className={cn("absolute bottom-0 overflow-hidden rounded-t-2xl bg-black shadow-xl ring-4 ring-muted", ["left-[62%] top-20 w-[40%]", "left-[42%] top-10 w-[42%]", "left-5 top-0 w-[48%] sm:left-6"][i])}>
              <Picture src={still(id)} className="object-top" />
              <span className={cn(DISPLAY, "absolute right-2 top-2 rounded-full bg-white px-2.5 py-1.5 leading-none text-black lining-nums", i === 2 ? "text-2xl" : "text-sm")}>{score}</span>
            </span>
          ))}
        </Tile>

        <Tile title={t("items.bleep")} className="bg-foreground text-background">
          <div className="absolute inset-x-5 inset-y-0 flex flex-col items-center justify-center gap-8 pb-6 sm:inset-x-6">
            <span className={"text-[2.75rem] font-extrabold leading-none tracking-tight sm:text-[3.25rem]"}>f***</span>
            <span className="flex h-16 w-full items-center gap-[3px]">
              {WAVE.map((height, i) => {
                const bleep = i >= BLEEP.from && i < BLEEP.to;
                return <span key={i} className={cn("flex-1", bleep ? "-mx-[2px] h-2/3 bg-background" : "rounded-full bg-background/30")} style={bleep ? undefined : { height: `${height * 100}%` }} />;
              })}
            </span>
          </div>
        </Tile>

        <Tile title={t("items.long")} className="col-span-2">
          <div className="absolute inset-x-5 inset-y-0 flex flex-col justify-center pb-5 sm:inset-x-6">
            <div className="flex gap-6 sm:gap-8">
              {[0, 1, 2].map((part) => (
                <div key={part} className="relative min-w-0 flex-1">
                  <div className="flex h-14 overflow-hidden rounded-xl bg-black sm:h-24">
                    {[0, 1].map((i) => <Picture key={i} src={EPISODES[part].still} className="min-w-0 flex-1" />)}
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-1.5 sm:gap-2">
                    {EPISODES[part].clips.slice(0, 3).map(({ id, poster }) => <Picture key={id} src={poster} className="aspect-[9/16] rounded-lg" />)}
                  </div>
                  {part > 0 && <span className="absolute -left-6 top-0 flex h-14 w-6 items-center justify-center sm:-left-8 sm:h-24 sm:w-8"><ClipIcon className="size-4 rotate-90 sm:size-5" /></span>}
                </div>
              ))}
            </div>
          </div>
        </Tile>
      </ul>
      <ul className="mx-auto mt-8 flex max-w-4xl flex-wrap justify-center gap-x-7 gap-y-2 font-medium text-muted-foreground">
        {MORE.map((key) => <li key={key}>{t(`more.${key}`)}</li>)}
      </ul>
    </>
  );
}
