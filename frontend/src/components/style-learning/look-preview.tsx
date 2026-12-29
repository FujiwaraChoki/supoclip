import type { CSSProperties, ReactNode } from "react";

import type { Letters, OwnLook } from "@/lib/own-look";
import { cn } from "@/lib/utils";

const letters = (value: Letters): CSSProperties["textTransform"] => (value === "upper" ? "uppercase" : value === "lower" ? "lowercase" : "none");
/** Pixels of the 1080-wide frame, as a share of this box's width. */
const px = (value: number) => `${(value / 1080) * 100}cqw`;
const family = (font: string) => `"${font}", system-ui, sans-serif`;
const rgba = (hex: string, alpha: number) => `${hex}${Math.round(alpha * 255).toString(16).padStart(2, "0")}`;

export type PreviewWord = { text: string; key?: boolean };

/** A clip in somebody's own look: their title and one line of captions over any picture (`children`), 9:16. */
export function LookPreview({ look, title, words, spoken, captions = true, className, children }: {
  look: OwnLook;
  title: string;
  /** The line on screen now, already cut to `look.captions.max_words`. */
  words: readonly PreviewWord[];
  /** Which of them is being said. */
  spoken?: number;
  captions?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  const { captions: line, title: head } = look;
  return (
    <div className={cn("relative aspect-[9/16] overflow-hidden bg-black [container-type:inline-size]", className)}>
      {children}
      {head.show && title && (
        <p className="absolute inset-x-[7%] m-0 text-center font-extrabold leading-[1.15]" style={{
          top: `${head.position * 100}%`, transform: "translateY(-50%)", fontFamily: family(head.font), fontSize: px(head.size),
          textTransform: letters(head.case), color: head.color,
          ...(head.style === "outline" ? { WebkitTextStroke: `${px(head.size * 0.12)} #000`, paintOrder: "stroke fill" } : {}),
        }}>
          <span style={head.style === "card" ? {
            background: head.background, padding: "0.14em 0.4em", borderRadius: "0.28em", boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone",
          } : undefined}>{title}</span>
        </p>
      )}
      {captions && words.length > 0 && (
        <p className="absolute inset-x-[6%] m-0 text-center font-extrabold leading-[1.15]" style={{
          top: `${(line.position === "auto" ? 0.68 : line.position) * 100}%`, transform: "translateY(-50%)", fontFamily: family(line.font),
          fontSize: px(line.size), textTransform: letters(line.case), color: line.color,
          textShadow: line.shadow ? "0 0.04em 0.18em rgb(0 0 0 / 0.65)" : undefined,
          ...(line.outline ? { WebkitTextStroke: `${px(line.outline * 2)} ${line.outline_color}`, paintOrder: "stroke fill" } : {}),
        }}>
          <span style={line.background ? { background: rgba(line.background, line.background_opacity), padding: "0.12em 0.36em", borderRadius: "0.22em" } : undefined}>
            {words.map((word, index) => {
              const lit = line.highlight === "spoken" ? index === spoken : line.highlight === "key" ? word.key : false;
              return (
                <span key={index}>
                  {index > 0 && " "}
                  <span style={!lit ? undefined : line.highlight_style === "box"
                    ? { background: line.highlight_color, padding: "0 0.14em", borderRadius: "0.16em" } : { color: line.highlight_color }}>{word.text}</span>
                </span>
              );
            })}
          </span>
        </p>
      )}
    </div>
  );
}
