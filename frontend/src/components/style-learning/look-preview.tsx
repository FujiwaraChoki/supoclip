"use client";

import { useLayoutEffect, useRef, type CSSProperties, type ReactNode } from "react";

import { lookFamily, useLookFonts } from "@/components/style-learning/look-fonts";
import { needsSpace } from "@/lib/fx/core/spacing";
import type { Letters, OwnCaptions, OwnLook, OwnTitle } from "@/lib/own-look";
import { BOX_PAD, captionBox, captionGroup, captionLines, EDGE, lineHeight, onBox, SHADOW, titleLayout } from "@/lib/own-look-layout";
import { cn } from "@/lib/utils";

const letters = (value: Letters): CSSProperties["textTransform"] => (value === "upper" ? "uppercase" : value === "lower" ? "lowercase" : "none");
/** Pixels of the 1080-wide frame, as a share of this box's width. */
const px = (value: number) => `${(value / 1080) * 100}cqw`;
const rgba = (hex: string, alpha: number) => `${hex}${Math.round(alpha * 255).toString(16).padStart(2, "0")}`;
/** `--fit` is what the text was shrunk by, 1 for text that fits. */
const type = (size: number, line: number) => ({ fontSize: `calc(${px(size)} * var(--fit, 1))`, lineHeight: line, fontWeight: 800 }) as const;
const outline = (width: string, color: string): CSSProperties => ({ WebkitTextStroke: `${width} ${color}`, paintOrder: "stroke fill", strokeLinejoin: "round" });

const SMALLEST = 28; // pixels of the frame; clips have no smaller text either

/** Shrinks the text until it needs at most `lines` lines, and closes a visible box around the lines it has, like the renderer does. */
function fitText(el: HTMLElement, size: number, lines: number, hug: boolean) {
  const width = () => el.getBoundingClientRect().width;
  const scaled = (scale: number) => el.style.setProperty("--fit", String(scale));
  /** The width of all of it in one line, or of its longest word. */
  const needed = () => {
    Object.assign(el.style, { width: lines === 1 ? "max-content" : "min-content", maxWidth: "none" });
    const wide = width();
    Object.assign(el.style, { width: "", maxWidth: "" });
    return wide;
  };
  Object.assign(el.style, { width: "100%", maxWidth: "" });
  const room = width();
  if (!room) return;
  const fits = (scale: number) => {
    scaled(scale);
    if (needed() > room * 1.002) return false;
    const { lineHeight, paddingTop, paddingBottom } = getComputedStyle(el);
    return lines === 1 || Math.round((el.clientHeight - parseFloat(paddingTop) - parseFloat(paddingBottom)) / parseFloat(lineHeight)) <= lines;
  };
  if (!fits(1)) {
    let good = Math.min(1, SMALLEST / size), bad = 1;
    for (let i = 0; i < 8; i++) {
      const middle = (good + bad) / 2;
      if (fits(middle)) good = middle; else bad = middle;
    }
    scaled(good);
  }
  if (!hug || lines === 1) return;
  const height = el.offsetHeight;
  let good = width(), bad = needed();
  for (let i = 0; i < 8; i++) {
    const middle = (good + bad) / 2;
    el.style.width = `${middle}px`;
    if (el.offsetHeight <= height) good = middle; else bad = middle;
  }
  const frame = el.closest("[data-look]")?.getBoundingClientRect().width ?? 0;
  // Of the frame, so that it stays right when the preview changes its size.
  el.style.width = frame ? `${((good + 0.1) / frame) * 100}cqw` : "";
}

/** Measures again when `key` changes: the text, the look, or a font that has arrived. */
function useFit(key: string, size: number, lines: number, hug = false) {
  const ref = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (ref.current) fitText(ref.current, size, lines, hug);
  }, [key, size, lines, hug]);
  return ref;
}

export type PreviewWord = { text: string; key?: boolean };

/**
 * A clip in somebody's own look: their title and one line of captions over any picture (`children`), 9:16. It follows the
 * rules of the templates clips are drawn with (`lib/own-look-layout.ts`), so that the clip looks like this.
 */
export function LookPreview({ look, title, words, spoken, captions = true, className, children }: {
  look: OwnLook;
  title: string;
  /** What is being said. Only as much as the look puts on screen at once is shown: the part around `spoken`. */
  words: readonly PreviewWord[];
  /** Which of them is being said. */
  spoken?: number;
  captions?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  const fonts = useLookFonts(look.captions.font, look.title.font);
  const group = captionGroup(look.captions, words, spoken);
  return (
    <div data-look="" className={cn("relative aspect-[9/16] overflow-hidden bg-black [container-type:inline-size]", className)}>
      {children}
      {captions && !look.template_captions && group.words.length > 0 && <Captions line={look.captions} words={group.words} spoken={spoken === undefined ? undefined : spoken - group.from} fonts={fonts} />}
      {look.title.show && title && <Title head={look.title} text={title} fonts={fonts} />}
    </div>
  );
}

function Captions({ line, words, spoken, fonts }: { line: OwnCaptions; words: readonly PreviewWord[]; spoken?: number; fonts: number }) {
  const lines = captionLines(line), box = captionBox(line), boxed = line.highlight_style === "box";
  const ref = useFit(JSON.stringify([line, words, fonts]), line.size, lines, line.background !== null);
  return (
    <div className="absolute flex items-center justify-center" style={{ left: px(box.x), top: px(box.y), width: px(box.w), height: px(box.h) }}>
      <p ref={ref} dir="auto" className="m-0 text-center text-balance break-keep" style={{
        width: line.background ? "fit-content" : "100%", maxWidth: "100%", whiteSpace: lines === 1 ? "nowrap" : undefined,
        ...type(line.size, lineHeight(line)), fontFamily: lookFamily(line.font), textTransform: letters(line.case), color: line.color,
        wordSpacing: line.highlight !== "none" && boxed ? "0.1em" : undefined,
        ...(line.outline ? outline(`${(2 * line.outline) / line.size}em`, line.outline_color) : {}),
        ...(line.background
          ? { padding: `${BOX_PAD[0]}em ${BOX_PAD[1]}em`, borderRadius: "0.28em", background: rgba(line.background, line.background_opacity) }
          : line.shadow ? { filter: SHADOW } : {}),
      }}>
        {words.map((word, index) => {
          const lit = line.highlight === "spoken" ? index === spoken : line.highlight === "key" && Boolean(word.key);
          return (
            <span key={index}>
              {index > 0 && needsSpace(words[index - 1]!.text, word.text) && " "}
              <span className="relative isolate inline-block" style={!lit ? undefined : boxed
                ? { color: onBox(line.color, line.highlight_color), WebkitTextStroke: 0 } : { color: line.highlight_color }}>
                {lit && boxed && <span aria-hidden className="absolute -z-10" style={{ inset: "0.04em -0.13em", borderRadius: "0.18em", background: line.highlight_color }} />}
                {word.text.replace(/[.,;:،、。，；：]+$/u, "") || word.text}
              </span>
            </span>
          );
        })}
      </p>
    </div>
  );
}

function Title({ head, text, fonts }: { head: OwnTitle; text: string; fonts: number }) {
  const { middle, width, pad, edge, key, marker, lineHeight: line } = titleLayout(head);
  const ref = useFit(JSON.stringify([head, text, fonts]), head.size, 3);
  const { before, word, after } = keyWord(text);
  return (
    <div className="absolute" style={{
      left: "50%", top: px(middle), width: px(width),
      // Around its place, but whole: a title of three lines near the edge grows inwards.
      translate: `-50% clamp(${px(EDGE - middle)}, -50%, calc(${px(1920 - EDGE - middle)} - 100%))`,
    }}>
      <p ref={ref} dir="auto" className="m-0 text-center text-balance" style={{
        width: "100%", ...type(head.size, line), fontFamily: lookFamily(head.font), textTransform: letters(head.case), color: head.color,
        ...(edge ? outline("0.12em", edge) : {}), ...(head.style === "card" ? {} : { filter: SHADOW }),
      }}>
        <span style={head.style === "card" ? {
          background: head.background, padding: `${pad}em 0.4em`, borderRadius: "0.26em", boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone",
        } : undefined}>
          {before}
          <span style={marker ? { color: key!, background: marker, borderRadius: "0.14em", padding: "0 0.12em", boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone" } : { color: key ?? undefined }}>{word}</span>
          {after}
        </span>
      </p>
    </div>
  );
}

/** Which word of a title has the accent: the last one of 3 to 14 letters, as in a clip nobody speaks in. With a voice the planner picks it. */
function keyWord(text: string) {
  const parts = text.split(/(\s+)/);
  for (let i = parts.length - 1; i > 1; i--) {
    const bare = parts[i]!.replace(/^[.,;:!?]+|[.,;:!?]+$/g, "").length;
    if (bare > 2 && bare <= 14) return { before: parts.slice(0, i).join(""), word: parts[i]!, after: parts.slice(i + 1).join("") };
  }
  return { before: text, word: "", after: "" };
}
