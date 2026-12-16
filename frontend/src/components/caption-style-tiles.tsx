"use client";

import { useId, useRef, type KeyboardEvent } from "react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";
import { Check, ScanFace } from "lucide-react";

import { ClassicCaptionPreview } from "./classic-caption-preview";
import { isFxTemplate } from "@/lib/fx/core/types";
import { FX_NEEDS_FACE } from "@/lib/fx/edit-style-request";
import { cn } from "@/lib/utils";

export const CaptionStyleCanvas = dynamic(() => import("./caption-style-canvas").then((module) => module.CaptionStyleCanvas), {
  ssr: false,
  loading: () => <span aria-hidden className="block aspect-[4/3] w-full bg-zinc-900" />,
});

export type CaptionStyleOption = { id: string; name?: string; description?: string; highlight_color?: string };

/**
 * Every caption style as one radio group of preview tiles (`data-tour="caption-styles"`). Arrow keys move between
 * tiles; selecting one is the caption template.
 */
export function CaptionStyleTiles({ options, value, onChange, disabled, className }: {
  options: readonly CaptionStyleOption[];
  value: string;
  onChange: (template: string) => void;
  disabled?: boolean;
  className?: string;
}) {
  const t = useTranslations("home");
  const idPrefix = useId();
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  if (!options.length) return null;
  const focusable = options.some((option) => option.id === value) ? value : options[0].id;
  const label = (option: CaptionStyleOption) => {
    const key = `animatedCaptions.templates.${option.id}`;
    if (!isFxTemplate(option.id)) return { name: option.name ?? option.id, description: option.description ?? "" };
    return {
      name: t.has(`${key}.name`) ? t(`${key}.name`) : option.name ?? option.id,
      description: t.has(`${key}.description`) ? t(`${key}.description`) : option.description ?? "",
    };
  };

  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = options[(index + step + options.length) % options.length];
    onChange(next.id);
    buttons.current.get(next.id)?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label={t("captionStyle")}
      data-tour="caption-styles"
      className={cn("grid grid-cols-3 gap-x-2 gap-y-3 sm:grid-cols-4", className)}
    >
      {options.map((option, index) => {
        const checked = option.id === value;
        const { name, description } = label(option);
        return (
          <button
            key={option.id}
            ref={(node) => { if (node) buttons.current.set(option.id, node); else buttons.current.delete(option.id); }}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-label={name}
            aria-describedby={description ? `${idPrefix}-${option.id}` : undefined}
            title={description || undefined}
            tabIndex={option.id === focusable ? 0 : -1}
            disabled={disabled}
            onClick={() => onChange(option.id)}
            onKeyDown={(event) => move(event, index)}
            className="group min-w-0 rounded-xl text-left outline-none disabled:opacity-50"
          >
            <span
              className={cn(
                "relative flex aspect-[5/3] items-center overflow-hidden rounded-xl ring-1 sm:aspect-[4/3] ring-border transition-[box-shadow,transform] duration-200 group-hover:ring-foreground/40 group-focus-visible:ring-2 group-focus-visible:ring-ring motion-safe:group-active:scale-[0.98]",
                checked && "ring-2 ring-brand ring-offset-2 ring-offset-background group-hover:ring-brand",
              )}
            >
              {isFxTemplate(option.id)
                ? <CaptionStyleCanvas template={option.id} line={t("animatedCaptions.demoLine")} sticker={t("animatedCaptions.demoSticker")} />
                : <ClassicCaptionPreview id={option.id} accent={option.highlight_color} />}
              {isFxTemplate(option.id) && FX_NEEDS_FACE.has(option.id) && (
                <span className="absolute bottom-1 left-1 flex size-4 items-center justify-center text-white/75" title={t("animatedCaptions.needsFace")}>
                  <ScanFace className="size-3" aria-hidden />
                  <span className="sr-only">{t("animatedCaptions.needsFace")}</span>
                </span>
              )}
            </span>
            <span className="mt-2 flex items-center justify-between gap-0.5 px-0.5 text-xs font-medium">
              <span className="truncate">{name}</span>
              {checked && <Check aria-hidden className="size-3.5 shrink-0 text-brand" strokeWidth={3} />}
            </span>
            {description && <span id={`${idPrefix}-${option.id}`} className="sr-only">{description}</span>}
          </button>
        );
      })}
    </div>
  );
}
