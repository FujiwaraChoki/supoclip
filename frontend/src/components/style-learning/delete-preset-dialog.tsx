"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { previewLook, type CaptionTemplateInfo } from "@/components/style-learning/settings";
import { SamplePreview } from "@/components/style-learning/sample-picture";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import type { ClipPreset } from "@/lib/clip-presets";

/** Asks before a preset goes for good. It starts on Cancel. `onDelete` answers false when it didn't work. */
export function DeletePresetDialog({ preset, templates, onDelete, onClose }: {
  preset: ClipPreset;
  templates: readonly CaptionTemplateInfo[];
  onDelete: (preset: ClipPreset) => Promise<boolean>;
  onClose: () => void;
}) {
  const t = useTranslations("styles");
  const cancel = useRef<HTMLButtonElement | null>(null);
  const [busy, setBusy] = useState(false);
  const { settings } = preset;
  return (
    <AlertDialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <AlertDialogContent className="w-[calc(100%-2rem)] max-w-[420px]" onOpenAutoFocus={(event) => { event.preventDefault(); cancel.current?.focus(); }} onCloseAutoFocus={(event) => event.preventDefault()}>
        <div className="flex gap-4">
          <SamplePreview look={previewLook(settings, templates)} whole={settings.output_format === "vertical_fit" || settings.output_format === "original"}
            captions={settings.add_subtitles !== false} still className="h-24 w-[54px] shrink-0 overflow-hidden rounded-[7px]" />
          <div className="min-w-0">
            <AlertDialogTitle className="font-display leading-snug tracking-tight [overflow-wrap:anywhere]">{t("delete.title", { name: preset.name })}</AlertDialogTitle>
            <AlertDialogDescription className="mt-1.5 text-pretty">{t("delete.body")}</AlertDialogDescription>
          </div>
        </div>
        <div className="mt-1 flex flex-wrap justify-end gap-2">
          <AlertDialogCancel ref={cancel} disabled={busy} className="mt-0">{t("cancel")}</AlertDialogCancel>
          <Button type="button" variant="destructive" disabled={busy} onClick={async () => {
            setBusy(true);
            if (!(await onDelete(preset))) setBusy(false);
          }}>{t("delete.confirm")}</Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
