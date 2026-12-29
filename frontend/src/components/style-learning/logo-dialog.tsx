"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { LogoControls } from "@/components/branding/logo-controls";
import { LogoLayer } from "@/components/branding/logo-layer";
import { SamplePreview } from "@/components/style-learning/sample-picture";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import type { LogoPlacement } from "@/lib/brand-logo";
import { cn } from "@/lib/utils";

export const sameLogo = (a: LogoPlacement | null, b: LogoPlacement | null) => {
  const plain = (logo: LogoPlacement | null) => logo && [logo.id, logo.x, logo.y, logo.size, logo.opacity, logo.enabled, logo.timing?.show_seconds, logo.timing?.hide_seconds];
  return JSON.stringify(plain(a)) === JSON.stringify(plain(b));
};

/** A sample video in a style, with the show's logo on it. With `onLogo` the logo can be dragged and resized there. */
export function BrandedPreview({ logo, onLogo, className, ...preview }: React.ComponentProps<typeof SamplePreview> & {
  logo: LogoPlacement | null;
  onLogo?: (logo: LogoPlacement) => void;
}) {
  return (
    <div className={cn("relative", className)}>
      <SamplePreview {...preview} className="size-full" />
      {logo?.enabled && <LogoLayer logo={logo} frame={{ width: 1080, height: 1920 }} disabled={!onLogo} onChange={(next) => onLogo?.(next)} />}
    </div>
  );
}

/** Put a show's logo on a style that isn't a preset yet. */
export function LogoDialog({ name, logo: stored, preview, onSave, onClose }: {
  name: string;
  logo: LogoPlacement | null;
  preview: Omit<React.ComponentProps<typeof SamplePreview>, "className">;
  onSave: (logo: LogoPlacement | null) => void;
  onClose: () => void;
}) {
  const t = useTranslations("styles");
  const tHome = useTranslations("home");
  const [logo, setLogo] = useState(stored);
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] max-w-[620px] flex-col gap-0 overflow-hidden p-0">
        <div className="px-5 pb-1 pt-5 sm:px-6">
          <DialogTitle className="pr-8 font-display text-lg font-semibold tracking-tight [overflow-wrap:anywhere]">{t("logo.title", { name })}</DialogTitle>
          <DialogDescription className="mt-1 text-sm">{t("logo.body")}</DialogDescription>
        </div>
        <div className="grid min-h-0 gap-5 overflow-y-auto px-5 pb-6 pt-4 sm:grid-cols-[208px_minmax(0,1fr)] sm:gap-7 sm:px-6">
          <BrandedPreview {...preview} logo={logo} onLogo={setLogo} className="mx-auto aspect-[9/16] w-[150px] self-start overflow-hidden rounded-xl sm:w-full" />
          <LogoControls logo={logo} onChange={setLogo} onRemove={() => setLogo(null)} />
        </div>
        <div className="flex items-center justify-end gap-2 border-t px-4 py-3">
          <Button type="button" variant="secondary" onClick={onClose}>{t("cancel")}</Button>
          <Button type="button" disabled={sameLogo(logo, stored)} onClick={() => { onSave(logo); onClose(); }} aria-label={`${t("edit.save")}: ${tHome("logo.title")}`}>{t("edit.save")}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
