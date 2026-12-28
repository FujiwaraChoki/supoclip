"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { SourceRangePicker } from "@/components/source-range-picker";
import { Switch } from "@/components/ui/switch";
import { wholeSource, type SourceRange, type SourceRangeLimits } from "@/lib/source-range";

/** For a video the plan takes whole: clip all of it (`part` null, the default) or only a part. */
export function ClipPartRow({ limits, part, onPartChange, disabled }: {
  limits: SourceRangeLimits;
  part: SourceRange | null;
  onPartChange: (part: SourceRange | null) => void;
  disabled?: boolean;
}) {
  const t = useTranslations("home.clipPart");
  const id = useId();
  return (
    <div data-testid="clip-part" className="min-w-0 flex-1 py-1.5">
      <div className="flex min-h-7 items-center gap-2 text-sm">
        <Switch id={id} checked={part !== null} disabled={disabled} onCheckedChange={(on) => onPartChange(on ? wholeSource(limits) : null)} />
        <label htmlFor={id}>{t("toggle")}</label>
      </div>
      {part && (
        <>
          <p className="mt-1 text-xs text-muted-foreground">{t("hint")}</p>
          <SourceRangePicker className="mt-3" {...limits} value={part} onChange={onPartChange} disabled={disabled} />
        </>
      )}
    </div>
  );
}
