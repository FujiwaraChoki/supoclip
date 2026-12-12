"use client";

import { useEffect, useRef, useState } from "react";
import { Play } from "lucide-react";
import { useTranslations } from "next-intl";
import type { MotionGraphic } from "@/lib/editor/document";
import { drawMotionGraphic } from "@/lib/editor/motion-graphics";
import { loadEditorFont } from "@/lib/editor/render";

const font = "Poppins-ExtraBold";

/** Render the same entrance and settled frame as Studio, without uploading any footage. */
export default function MotionGraphicsPreview({ thumbnail }: { thumbnail: string | null }) {
  const t = useTranslations("common.motionGraphics");
  const canvas = useRef<HTMLCanvasElement>(null);
  const samples = [
    { kind: "counter", text: "$100,000" },
    { kind: "trend", text: "+240%" },
    { kind: "list", text: t("step") },
  ] as const;
  const [sample, setSample] = useState<(typeof samples)[number]>(samples[0]);

  useEffect(() => {
    const element = canvas.current;
    const ctx = element?.getContext("2d");
    if (!element || !ctx) return;
    const { width, height } = element;
    const cue: MotionGraphic = { id: "sample", start: 0, end: 2, ...sample };
    let frame = 0;
    let cancelled = false;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const draw = (time: number) => {
      ctx.clearRect(0, 0, width, height);
      drawMotionGraphic(ctx, cue, time, width, height, font, 0.8);
    };
    const play = () => {
      if (cancelled) return;
      const started = performance.now();
      const tick = (now: number) => {
        const time = Math.max(0, (now - started) / 1000);
        draw(Math.min(time, 0.8));
        if (time < 0.8) frame = requestAnimationFrame(tick);
      };
      if (reduced) draw(0.8);
      else frame = requestAnimationFrame(tick);
    };
    void loadEditorFont(font).then(play, play);
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
    };
  }, [sample]);

  return (
    <div className="space-y-3">
      <div className="relative aspect-[16/9] overflow-hidden rounded-xl bg-stone-900">
        {thumbnail && (
          <div className="absolute inset-0 scale-110 bg-cover bg-center opacity-60 blur-[2px]" style={{ backgroundImage: `url(${thumbnail})` }} />
        )}
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_22%,#917768a8,transparent_90%)]" />
        <canvas ref={canvas} width={1080} height={1080} className="absolute top-1/2 w-full -translate-y-1/2" role="img" aria-label={sample.text} />
        <p className="absolute inset-x-3 bottom-[11%] text-center text-xs font-medium text-white drop-shadow sm:text-base">
          {t(sample.kind)}
        </p>
      </div>
      <div role="group" aria-label={t("preview")} className="flex flex-wrap items-center justify-center gap-2">
        <span className="w-full text-center text-xs text-muted-foreground sm:w-auto">{t("preview")}</span>
        {samples.map(item => (
          <button
            key={item.kind}
            type="button"
            onClick={() => setSample(item)}
            aria-pressed={sample.kind === item.kind}
            className="flex items-center gap-1 rounded-full border px-2.5 py-1.5 text-xs font-medium hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring aria-pressed:border-foreground aria-pressed:bg-accent"
          >
            <Play aria-hidden className="size-3" />{item.text}
          </button>
        ))}
      </div>
    </div>
  );
}
