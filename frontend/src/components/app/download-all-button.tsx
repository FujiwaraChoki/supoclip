"use client";

import { useTranslations } from "next-intl";
import { DownloadIcon, LoadingIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/** "Download all" for a generation: one streamed ZIP of the original files. */
export function DownloadAllButton({ label, hint, busy, onClick }: {
  label: string;
  hint: string;
  /** The ZIP's preflight is running. */
  busy: boolean;
  onClick: () => void;
}) {
  const t = useTranslations("task");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="sm" variant="outline" className="h-8 bg-background" aria-busy={busy} disabled={busy} onClick={onClick}>
          {busy ? <LoadingIcon className="size-4 animate-spin" /> : <DownloadIcon className="size-4" />}
          <span className="max-sm:sr-only">{busy ? t("preparingDownload") : label}</span>
        </Button>
      </TooltipTrigger>
      <TooltipContent>{hint}</TooltipContent>
    </Tooltip>
  );
}
