"use client";

import { useTranslations } from "next-intl";
import { ChevronDown, Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EXPORT_PRESETS } from "@/lib/clip-actions";

/** Format choices apply only to the file downloaded now. */
export function ClipDownload({ onDownload, disabled, title, large, compact }: {
  onDownload: (preset: string) => void;
  disabled: boolean;
  title?: string;
  large?: boolean;
  compact?: boolean;
}) {
  const t = useTranslations("task");
  return (
    <div className={large ? "inline-flex max-md:flex-1" : "inline-flex"}>
      <Button variant="outline" size={large ? "lg" : compact ? "icon-sm" : "sm"}
        className={large ? "flex-1 rounded-r-none focus-visible:z-10 max-sm:has-[>svg]:px-3" : "rounded-r-none focus-visible:z-10"}
        disabled={disabled} onClick={() => onDownload("original")}
        aria-label={title ? t("downloadNamed", { title }) : t("download")} title={compact ? t("download") : undefined}>
        {disabled ? <Loader2 className="animate-spin" /> : <Download />}{!compact && t("download")}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size={large ? "icon-lg" : "icon-sm"} disabled={disabled} className="rounded-l-none border-l-0"
            aria-label={t("downloadFormat")} title={t("downloadFormat")}><ChevronDown /></Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <div className="px-2 py-1.5 text-xs text-muted-foreground">{t("downloadAs")}</div>
          <DropdownMenuItem onSelect={() => onDownload("original")}>{t("original")}</DropdownMenuItem>
          <DropdownMenuSeparator />
          {EXPORT_PRESETS.map(({ id, label }) => (
            <DropdownMenuItem key={id} onSelect={() => onDownload(id)}>{label}</DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
