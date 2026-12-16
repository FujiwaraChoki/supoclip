"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { cn } from "@/lib/utils";
import { DEFAULT_EFFECTS, type CaptionLook, type CaptionStyle, type EditDocument } from "@/lib/editor/document";
import type { SavedStyle } from "@/lib/studio-settings";

export type SampleTemplate = {
  id: string; name: string; font_family?: string; font_size?: number; font_color?: string;
  studio_style?: CaptionStyle; studio_look?: CaptionLook;
};

export function CaptionPosition({ value, onChange, disabled }: {
  value: number | null;
  onChange: (position: number | null) => void;
  disabled?: boolean;
}) {
  const t = useTranslations("home.studio");
  return <fieldset disabled={disabled} className="space-y-2">
    <legend className="text-sm text-muted-foreground">{t("position")}</legend>
    <div className="grid grid-cols-4 gap-1.5">
      {([["auto", null], ["top", .23], ["middle", .5], ["bottom", .78]] as const).map(([key, position]) => (
        <button type="button" key={key} aria-pressed={value === position} onClick={() => onChange(position)}
          className={cn("rounded-md border px-1 py-1.5 text-xs font-medium disabled:opacity-50",
            value === position ? "border-primary bg-primary text-primary-foreground" : "border-input text-muted-foreground hover:bg-accent")}>
          {t(key)}
        </button>
      ))}
    </div>
  </fieldset>;
}

/** A magnified caption sample, drawn by the same renderer as Studio. */
export function CaptionSample({ template, saved, text, font, size, color, position }: {
  template?: SampleTemplate;
  saved?: SavedStyle;
  text: string;
  font: string | null;
  size: number | null;
  color: string | null;
  position?: number | null;
}) {
  const t = useTranslations("home.studio");
  const home = useTranslations("home");
  const canvas = useRef<HTMLCanvasElement>(null);
  const [fontError, setFontError] = useState(false);
  const sample = text.trim() || home("previewCaptions");
  useEffect(() => {
    const element = canvas.current;
    if (!element || typeof CanvasRenderingContext2D === "undefined") return;
    const ctx = element.getContext("2d");
    if (!ctx) return;
    const base = template?.studio_style;
    const captions: CaptionStyle = saved?.captions ?? {
      enabled: true, template: template?.id ?? "default", background: true, wordsPerLine: 4, accent: "#FACC15",
      ...base, font: font ?? base?.font ?? template?.font_family ?? "TikTokSans-Regular",
      color: color ?? base?.color ?? template?.font_color ?? "#FFFFFF",
      size: Math.min(132, Math.max(26, Math.round((size ?? template?.font_size ?? 24) * 1080 / 560))),
      y: .5,
    };
    const words = sample.split(/\s+/).slice(0, Math.min(4, captions.wordsPerLine));
    const doc: EditDocument = {
      version: 1, effects: DEFAULT_EFFECTS, volume: 1, muted: false,
      segments: [{ id: "sample", start: 0, end: words.length }],
      framing: { aspect: "original", fit: "cover", x: .5, y: .5, zoom: 1 },
      captions: { ...captions, y: Math.max(.21, Math.min(.79, saved
        ? captions.y + saved.placement.y : position ?? base?.y ?? .65)) },
      words: words.map((text, i) => ({ id: String(i), text, start: i, end: i + 1, highlight: false })),
      textTransforms: { captions: { x: 0, y: 0, scale: saved?.placement.scale ?? 1 } },
    };
    let ignore = false;
    async function paint() {
      const renderer = await import("@/lib/editor/render");
      if (ignore) return;
      const looks = template?.studio_look ? { [template.id]: template.studio_look } : undefined;
      const draw = () => {
        const time = Math.min(1.35, words.length - .5);
        const { width, height } = ctx!.canvas;
        // Magnify the lettering on small screens. Fit the actual lines and
        // leave room for outlines, even for a large or off-centre saved style.
        let scale = Math.min(1.9 * (saved?.placement.scale ?? 1), 160 / captions.size);
        const preview = { ...doc, textTransforms: { captions: { x: 0, y: 0, scale } } };
        for (let step = 0; step < 8; step++) {
          const bounds = renderer.textLayerBounds(ctx!, preview, width, height, time, "captions", looks);
          if (!bounds) break;
          const fit = Math.min((width - 36) / bounds.width, (height - 44) / bounds.height);
          if (fit < 1) {
            scale *= Math.min(.92, fit);
            preview.textTransforms.captions.scale = scale;
            continue;
          }
          const dx = .5 - (bounds.width / 2 + 16) / width;
          const dy = .5 - (bounds.height / 2 + 16) / height;
          preview.textTransforms.captions.x = Math.min(dx, Math.max(-dx, saved?.placement.x ?? 0));
          preview.captions = { ...doc.captions, y: Math.max(.5 - dy, Math.min(.5 + dy, doc.captions.y)) };
          break;
        }
        renderer.drawEditorTextLayer(ctx!, preview, width, height, time, looks, "captions");
      };
      draw();
      const failed = await renderer.loadEditorFont(captions.font).then(() => false, () => true);
      if (ignore) return;
      setFontError(failed);
      if (!failed) draw();
    }
    void paint();
    return () => { ignore = true; };
  }, [font, color, size, saved, sample, template, position]);
  if (saved && !saved.captions.enabled) {
    return <p className="rounded-xl bg-muted p-5 text-center text-sm">{home("noCaptions")}</p>;
  }
  return <>
    <canvas ref={canvas} width={1080} height={436} aria-label={t("preview")}
      className="aspect-[1080/436] w-full rounded-xl bg-gradient-to-br from-zinc-700 to-zinc-950" />
    {fontError && <p className="text-xs text-amber-700 dark:text-amber-400">{t("fontError")}</p>}
  </>;
}
