"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { parseOwnLook } from "@/lib/own-look";
import { type LearnedClip, type LearnedStyle, type LearningRun, posterUrl, videoUrl } from "@/lib/style-learning";
import { cn } from "@/lib/utils";

import { LookPreview, type PreviewWord } from "./look-preview";

/** The clip a style is shown on: one of its own, with a picture if there is any. */
export function coverOf(run: LearningRun, style: LearnedStyle): LearnedClip | undefined {
  const own = run.clips.filter((clip) => clip.style_id === style.id);
  return own.find((clip) => clip.has_poster) ?? own[0];
}

/** Sizes up to six 9:16 cards with a caption so they fill a box without a scroll bar. Pure. */
export function arrangeCards(count: number, width: number, height: number) {
  const gap = width < 700 ? 12 : Math.min(44, width * 0.036);
  const caption = 48;
  let best = { columns: 1, width: 0, gap };
  for (let rows = 1; rows <= Math.min(3, count); rows++) {
    const columns = Math.ceil(count / rows);
    const wide = (width - gap * (columns - 1)) / columns;
    const high = ((height - 14 * (rows - 1)) / rows - caption) * 0.5625;
    const card = Math.max(40, Math.min(260, wide, high));
    if (card > best.width) best = { columns, width: card, gap };
  }
  return best;
}

/** The sample caption, cut into lines of at most `most` words, one word after the other. */
function useSpoken(words: readonly PreviewWord[], most: number, still: boolean) {
  const [at, setAt] = useState(0);
  useEffect(() => {
    if (still) return;
    const timer = setInterval(() => setAt((now) => (now + 1) % words.length), 420);
    return () => clearInterval(timer);
  }, [still, words.length]);
  const line = Math.floor(at / most) * most;
  return { line: words.slice(line, line + most), spoken: at - line };
}

function StyleCard({ run, style, shown, width }: { run: LearningRun; style: LearnedStyle; shown: boolean; width: number }) {
  const t = useTranslations("learning");
  const still = usePrefersReducedMotion();
  const look = parseOwnLook((style.settings.edit_style as { look?: unknown } | undefined)?.look);
  const words = t("sample.captions").split("|").map((text) => ({ text: text.replaceAll("*", ""), key: text.includes("*") }));
  const { line, spoken } = useSpoken(words, look?.captions.max_words ?? 4, still);
  const clip = coverOf(run, style);
  const poster = clip?.has_poster ? posterUrl(run.id, clip.id) : undefined;
  const picture = "absolute inset-0 size-full object-cover";
  const own = clip?.has_video && !still
    ? <video src={videoUrl(run.id, clip.id)} poster={poster} className={picture} muted loop playsInline autoPlay preload="metadata" />
    // eslint-disable-next-line @next/next/no-img-element
    : poster ? <img src={poster} alt="" className={picture} /> : <div className="absolute inset-0 bg-gradient-to-b from-neutral-500 to-neutral-800" />;
  // Their own words are burned into the clip, at the top and the bottom: they blur away under the new ones.
  const media = (
    <>
      {own}
      <div className="absolute inset-0 bg-black/20 backdrop-blur-xl [mask-image:linear-gradient(black_25%,transparent_37%,transparent_60%,black_70%)]" />
    </>
  );
  return (
    <li className="min-w-0 text-center" style={{ width }}>
      <div data-style-card={style.id} className={cn("overflow-hidden rounded-xl opacity-0 transition-opacity duration-700", shown && "opacity-100")}>
        {look
          ? <LookPreview look={look} title={t("sample.title")} words={line} spoken={spoken} captions={style.settings.add_subtitles !== false}>{media}</LookPreview>
          : <div className="relative aspect-[9/16] overflow-hidden bg-black">{media}</div>}
      </div>
      <p title={style.name} className={cn(
        "mt-2 line-clamp-2 min-h-10 translate-y-1.5 text-[12.5px] font-semibold leading-5 text-balance break-words opacity-0 transition-[opacity,transform] delay-300 duration-500 ease-out md:text-sm",
        shown && "translate-y-0 opacity-100",
      )}>
        {style.name}
      </p>
    </li>
  );
}

/** The finished styles, over the person's own clips. `revealed` of them are visible. */
export function StyleCards({ run, revealed, room }: { run: LearningRun; revealed: number; room: { width: number; height: number } }) {
  const t = useTranslations("learning");
  const { columns, width, gap } = arrangeCards(run.styles.length, room.width, room.height);
  return (
    <ul aria-label={t("yourStyles")} className="flex flex-wrap justify-center gap-y-3.5" style={{ columnGap: gap, maxWidth: Math.ceil(columns * width + (columns - 1) * gap) + 1 }}>
      {run.styles.map((style, index) => <StyleCard key={style.id} run={run} style={style} shown={index < revealed} width={width} />)}
    </ul>
  );
}
