"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { ChevronDown, Download, Loader2, Scissors, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EXPORT_PRESETS } from "@/lib/clip-actions";
import type { WallClip } from "./clip-wall";

function draftAction(clip: WallClip) {
  if (clip.editor_status === "failed") return "editorState.retry";
  return clip.editor_status === "draft" ? "editorState.resume" : null;
}

/** The button saves the current MP4. The arrow offers the same clip resized for a platform; nothing is published. */
export function ClipDownload({ onDownload, disabled, title }: {
  onDownload: (preset: string) => void;
  disabled: boolean;
  title?: string;
}) {
  const t = useTranslations("task");
  return (
    <div className="inline-flex max-sm:grow max-[380px]:w-full">
      <Button className="flex-1 rounded-r-none focus-visible:z-10"
        disabled={disabled} onClick={() => onDownload("original")}
        aria-label={title ? t("downloadNamed", { title }) : t("download")}>
        {disabled ? <Loader2 className="animate-spin" /> : <Download />}{t("download")}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button size="icon" disabled={disabled} className="rounded-l-none border-l border-primary-foreground/25"
            aria-label={t("downloadFormat")} title={t("downloadFormat")}><ChevronDown /></Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <div className="px-2 py-1.5 text-xs text-muted-foreground">{t("downloadAs")}</div>
          <DropdownMenuItem onSelect={() => onDownload("original")}>
            {t("original")}<span className="ml-auto pl-4 text-xs text-muted-foreground">{t("defaultFormat")}</span>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          {EXPORT_PRESETS.map(({ id, label }) => (
            <DropdownMenuItem key={id} onSelect={() => onDownload(id)}>{t("downloadFor", { platform: label })}</DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

/** What someone does with a finished clip, in the same order everywhere: download, then edit, then share. */
export function ClipActions({ clip, taskId, editable, busy, title, onDownload, onShare, shareLabel, sharing, children }: {
  clip: WallClip;
  taskId: string;
  editable: boolean;
  busy: boolean;
  title?: string;
  onDownload: (preset: string) => void;
  onShare?: () => void;
  /** What the link covers; one clip unless said otherwise. */
  shareLabel?: string;
  sharing?: boolean;
  /** Publishing. */
  children?: ReactNode;
}) {
  const t = useTranslations("task");
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ClipDownload title={title} disabled={busy} onDownload={onDownload} />
      {editable && (
        <Button variant="outline" asChild className="max-sm:flex-auto">
          <Link href={`/tasks/${taskId}/edit?clip=${clip.id}`}><Scissors />{t(draftAction(clip) ?? "edit")}</Link>
        </Button>
      )}
      {onShare && (
        <Button size="icon" variant="outline" onClick={onShare} disabled={sharing}
          aria-label={shareLabel ?? t("review.shareClip")} title={shareLabel ?? t("review.shareClip")}>
          <Share2 />
        </Button>
      )}
      {children}
    </div>
  );
}
