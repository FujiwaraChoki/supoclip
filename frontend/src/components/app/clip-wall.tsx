"use client";

import Link from "next/link";
import { memo, useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import {
  Check, ChevronDown, ChevronLeft, ChevronRight, Download, Flame, Loader2, MessageSquare,
  Heart, Play, Scissors, Share2, SkipForward, Star, Trash2, TrendingUp,
} from "lucide-react";
import { ClipCover, ScoreRing } from "@/components/app/clip-cover";
import DynamicVideoPlayer from "@/components/dynamic-video-player";
import { TranscriptPreview } from "@/components/transcript-preview";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { getClipUrl } from "@/lib/clip-actions";
import { formatClipDuration } from "@/lib/generations";
import { DELAY_MESSAGE_KEYS, isDownloadRecovery } from "@/lib/download-recovery";
import { estimateRemainingSeconds, isDownloadOverdue, seriesEtaRange, type EtaPhase } from "@/lib/processing-eta";
import { cn } from "@/lib/utils";
import { SINGLE_OUTPUT, type SourceRange, type Workflow, type WorkflowClipFields } from "@/lib/workflows";

export interface WallClip extends WorkflowClipFields {
  id: string;
  filename: string;
  media_version?: string;
  review_status?: "kept" | "skipped" | null;
  reasoning?: string | null;
  editor_status?: "draft" | "saving" | "edited" | "failed" | "restyled" | "restyle_failed" | null;
  start_time: string;
  end_time: string;
  duration: number;
  text: string;
  relevance_score: number;
  clip_order: number;
  video_url: string;
  thumbnail_url?: string | null;
  virality_score: number;
  hook_score: number;
  engagement_score: number;
  value_score: number;
  shareability_score: number;
  hook_type: string | null;
  hook_title: string | null;
}

type TaskT = ReturnType<typeof useTranslations<"task">>;

/** Parts, recaps and trailers are planned pieces, not scored picks. */
const UNSCORED_ROLES = new Set(["part", "recap", "trailer"]);

export function isPart(clip: WorkflowClipFields): clip is WorkflowClipFields & { part_number: number } {
  return clip.workflow_role === "part" && typeof clip.part_number === "number";
}

export function showsScore(clip: Pick<WallClip, "virality_score" | "workflow_role">) {
  return clip.virality_score > 0 && !UNSCORED_ROLES.has(clip.workflow_role ?? "");
}

// "Part 2: ", "Teil 2 – ", "第2部分：", "Parte 2 · " in front of a burned-in hook title.
const PART_PREFIX = /^\s*\S{0,12}?\s*(\d+)\s*\S{0,3}?\s*[:：–—\-·|]\s*/u;

/** A part's own title: the planned title, else its hook title without the "Part n:" label. */
export function partTitle(clip: { hook_title?: string | null } & Pick<WallClip, "part_number" | "workflow_meta">): string | null {
  const planned = clip.workflow_meta?.title?.trim();
  if (planned) return planned;
  const hook = clip.hook_title?.trim();
  if (!hook) return null;
  const match = PART_PREFIX.exec(hook);
  if (match && Number(match[1]) === clip.part_number) return hook.slice(match[0].length).trim() || null;
  return hook;
}

/**
 * The clip's title. Parts show their own title (their number is badged next
 * to it), else "Part n"; other clips their hook title, else "Clip n".
 */
export function clipTitle(clip: WallClip, t: TaskT) {
  if (isPart(clip)) return partTitle(clip) ?? t("partLabel", { n: clip.part_number });
  return clip.hook_title || t("clipNumber", { order: clip.clip_order });
}

/** Seconds as M:SS, or H:MM:SS past an hour, for pointing into the source video. */
export function sourceTimestamp(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const mins = Math.floor((whole % 3600) / 60);
  const secs = (whole % 60).toString().padStart(2, "0");
  return hours ? `${hours}:${mins.toString().padStart(2, "0")}:${secs}` : `${mins}:${secs}`;
}

/** The planned source ranges of a clip stitched from several moments, else null. */
function sourceMoments(clip: WallClip): SourceRange[] | null {
  const ranges = clip.workflow_meta?.ranges;
  return Array.isArray(ranges) && ranges.length > 1 ? ranges : null;
}

export function draftAction(clip: WallClip) {
  if (clip.editor_status === "failed") return "editorState.retry";
  return clip.editor_status === "draft" ? "editorState.resume" : null;
}

export function EditStatus({ clip }: { clip: WallClip }) {
  const t = useTranslations("task");
  if (!clip.editor_status) return null;
  return (
    <span className={cn(
      "inline-flex items-center gap-1 text-xs font-medium",
      (clip.editor_status === "failed" || clip.editor_status === "restyle_failed") ? "text-destructive"
        : clip.editor_status === "draft" ? "text-amber-700 dark:text-amber-300" : "text-muted-foreground",
    )}>
      {clip.editor_status === "saving" && <Loader2 className="size-3 animate-spin" />}
      {clip.editor_status === "edited" && <Check className="size-3" />}
      {t(`editorState.${clip.editor_status}`)}
    </span>
  );
}

export function whyPicked(clip: WallClip) {
  return clip.workflow_meta?.why?.trim() || (showsScore(clip) ? clip.reasoning?.trim() : "");
}

export const ClipTile = memo(function ClipTile({ clip, taskId, busy, best, editable, partTotal, onOpen, onDownload, onDelete, onKeep, reviewing, single, toolbar, score }: {
  clip: WallClip;
  taskId: string;
  busy: boolean;
  best: boolean;
  editable: boolean;
  score?: React.ReactNode;
  single?: boolean;
  toolbar?: React.ReactNode;
  /** Parts in the series, for the "Part n of N" badge. */
  partTotal?: number;
  onOpen: () => void;
  onDownload: () => void;
  onDelete?: () => void;
  onKeep?: () => void;
  reviewing?: boolean;
}) {
  const t = useTranslations("task");
  const title = clipTitle(clip, t);
  const why = whyPicked(clip);
  const kept = clip.review_status === "kept";
  return (
    <article className={cn("group @container animate-rise", single && "mx-auto flex max-w-4xl flex-col gap-6 md:flex-row md:gap-9")}>
      <div className={cn("relative", single && "contents")}>
      <button
        type="button"
        onClick={onOpen}
        aria-label={t("preview", { title })}
        className={cn("block rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
          single ? "order-1 max-w-full shrink-0 self-center md:order-none md:max-w-[53%] md:self-start" : "w-full")}
      >
        <ClipCover
          key={clip.media_version}
          src={getClipUrl(clip.video_url, clip.media_version ?? clip.filename)}
          poster={clip.thumbnail_url ? getClipUrl(clip.thumbnail_url) : null}
          fit={single ? "natural" : "contain"}
          className={cn("rounded-xl ring-1 ring-black/5 transition-shadow duration-200 group-hover:shadow-xl",
            single ? "max-w-full shadow-md" : "aspect-[9/16]")}
        >
          <div className={cn("pointer-events-none absolute inset-0 bg-gradient-to-t via-transparent",
            single ? "from-black/35 to-transparent" : "from-black/75 to-black/25")} />
          {isPart(clip) ? (
            <span className="absolute left-2 top-2 rounded-full bg-black/60 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-white backdrop-blur">
              {partTotal ? t("partOf", { n: clip.part_number, total: partTotal }) : t("partLabel", { n: clip.part_number })}
            </span>
          ) : best && !single && (
            <span className="absolute left-2 top-2 inline-flex max-w-[calc(100%-3.5rem)] items-center gap-1 rounded-full bg-brand px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-brand-foreground shadow">
              <Flame className="size-3 shrink-0 @max-[180px]:hidden" />{t("topPick")}
            </span>
          )}
          {clip.review_status === "skipped" && <span className="absolute bottom-2 left-2 max-w-[calc(100%-4rem)] rounded bg-black/65 px-1.5 py-0.5 text-xs break-words text-white @max-[195px]:bottom-8 @max-[195px]:max-w-[calc(100%-1rem)]">{t("review.skipped")}</span>}
          <span className={cn("absolute inset-0 flex items-center justify-center transition-opacity",
            single ? "group-hover:opacity-70" : "opacity-0 group-hover:opacity-100")}>
            <span className="flex size-12 items-center justify-center rounded-full bg-white/90 text-black shadow-lg"><Play className="ml-0.5 size-5 fill-current" /></span>
          </span>
          <span className="absolute bottom-2 right-2 rounded bg-black/60 px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-white">{formatClipDuration(clip.duration)}</span>
        </ClipCover>
      </button>
      {onKeep && (
        <button type="button" onClick={onKeep} disabled={reviewing} aria-pressed={kept}
          aria-label={t("review.keepNamed", { title })}
          className="absolute right-2 top-2 flex size-9 items-center justify-center rounded-full bg-black/60 text-white backdrop-blur-sm transition hover:bg-black/80 focus-visible:outline-2 focus-visible:outline-white">
          <Heart className={cn("size-4", kept && "fill-rose-400 text-rose-400")} />
        </button>
      )}
      </div>
      <div className={single ? "contents md:block md:min-w-0 md:flex-1 md:pt-3" : "mt-2.5 px-0.5"}>
        <div className="flex flex-col">
          {single ? (
            <h2 className="font-display text-xl font-bold tracking-tight break-words sm:text-2xl">{title}</h2>
          ) : (
            <h3 className="line-clamp-2 text-sm font-semibold leading-snug">{title}</h3>
          )}
          {!single && why && <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted-foreground">{why}</p>}
          <p className={cn("flex flex-wrap items-center gap-x-2 gap-y-1 text-xs tabular-nums text-muted-foreground", score && showsScore(clip) ? "order-first mb-1.5" : "mt-0.5")}>
            {score}
            <span>{clip.start_time && (single || !clip.end_time ? t("sourceMoment", { time: clip.start_time }) : <>{clip.start_time} – {clip.end_time}</>)}</span>
            {editable && <EditStatus clip={clip} />}
          </p>
          <div className={single ? "mt-4 flex flex-wrap items-center gap-2" : "mt-2 flex flex-wrap items-center gap-1"}>
            <Button size="sm" variant={single ? "default" : "outline"}
              className={single ? undefined : "h-8 flex-1 px-2 text-xs @max-[280px]:w-9 @max-[280px]:flex-none @max-[280px]:has-[>svg]:px-0 @max-[200px]:h-9"}
              onClick={onDownload} disabled={busy} aria-label={t("downloadNamed", { title })} title={t("download")}>
              {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Download className="size-3.5" />}
              <span className={single ? undefined : "hidden @min-[280px]:inline"}>{t("download")}</span>
            </Button>
            {editable && (
              <Button size="sm" variant="outline" className={single ? undefined : "h-8 px-2 text-xs @max-[280px]:flex-1 @max-[200px]:h-9 @max-[200px]:has-[>svg]:px-1"} asChild>
                <Link href={`/tasks/${taskId}/edit?clip=${clip.id}`}><Scissors className={cn("size-3.5", !single && "@max-[165px]:hidden")} />
                  {t(single ? draftAction(clip) ?? "edit" : "edit")}
                </Link>
              </Button>
            )}
            {onDelete && (
              <Button size="icon-sm" variant="ghost"
                className={cn("size-8 text-muted-foreground hover:bg-destructive/10 hover:text-destructive",
                  !single && editable && "@max-[200px]:hidden")}
                onClick={onDelete} aria-label={t("deleteClip")}>
                <Trash2 className="size-3.5" />
              </Button>
            )}
          </div>
          {toolbar && <div className="mt-3 flex flex-wrap items-center gap-3">{toolbar}</div>}
        </div>
        {single && (why || clip.text) && (
          <div className="order-2 space-y-5 break-words md:mt-6">
            {why && <p className="text-sm leading-relaxed text-muted-foreground">{why}</p>}
            {clip.text && <TranscriptPreview text={clip.text} clipTitle={title} />}
          </div>
        )}
      </div>
    </article>
  );
});

const BREAKDOWN = [
  { key: "hook_score", labelKey: "hook", icon: MessageSquare },
  { key: "engagement_score", labelKey: "engagement", icon: TrendingUp },
  { key: "value_score", labelKey: "value", icon: Star },
  { key: "shareability_score", labelKey: "shareability", icon: Share2 },
] as const;

function ScoreDetails({ clip, hookLabel }: { clip: WallClip; hookLabel?: string }) {
  const t = useTranslations("task");
  return (
    <>
      <div className="flex items-center gap-3">
        <ScoreRing score={clip.virality_score} size={56} className="text-foreground [&>span]:text-base" />
        <div>
          <p className="text-sm font-semibold">{t("virality")}</p>
          {Number.isFinite(clip.relevance_score) && <p className="text-xs text-muted-foreground">
            {hookLabel
              ? t("relevanceWithHook", { hook: hookLabel, percent: Math.round(clip.relevance_score * 100) })
              : t("relevance", { percent: Math.round(clip.relevance_score * 100) })}
          </p>}
        </div>
      </div>
      {BREAKDOWN.some(({ key }) => clip[key] > 0) && <div className="mt-4 grid gap-x-4 gap-y-3 @min-[23rem]:grid-cols-2">
        {BREAKDOWN.map(({ key, labelKey, icon: Icon }) => (
          <div key={key} className="space-y-1.5">
            <div className="flex items-center justify-between gap-1 text-xs">
              <span className="flex min-w-0 items-center gap-1.5 text-muted-foreground [overflow-wrap:anywhere]"><Icon className="size-3 shrink-0" />{t(`scores.${labelKey}`)}</span>
              <span className="shrink-0 font-medium tabular-nums">{clip[key]}/25</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-foreground transition-[width] duration-500" style={{ width: `${(clip[key] / 25) * 100}%` }} />
            </div>
          </div>
        ))}
      </div>}
    </>
  );
}

export function ViralityScore({ clip, hookLabel, compact = false }: { clip: WallClip; hookLabel?: string; compact?: boolean }) {
  const t = useTranslations("task");
  if (!showsScore(clip)) return null;
  const label = `${t("virality")} ${clip.virality_score}/100`;
  const content = (
    <>
      <Flame className="size-4 fill-brand/15 text-brand" />
      {!compact && <span>{t("virality")}</span>}
      <span className="font-semibold tabular-nums">{clip.virality_score}<span className="font-normal text-muted-foreground">/100</span></span>
    </>
  );
  const style = cn("inline-flex shrink-0 items-center gap-1 rounded-full bg-brand/10 text-xs font-medium text-foreground",
    compact ? "h-7 px-2" : "min-h-8 gap-1.5 px-2.5");
  if (!Number.isFinite(clip.relevance_score) && !BREAKDOWN.some(({ key }) => clip[key] > 0)) {
    return <span aria-label={label} role="img" className={style}>{content}</span>;
  }
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" aria-label={label} title={t("review.details")}
          className={cn(style, "transition-colors hover:bg-brand/20 focus-visible:outline-2 focus-visible:outline-ring data-[state=open]:bg-brand/20")}>
          {content}<ChevronDown className="size-3.5 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" collisionPadding={12} aria-label={t("review.details")}
        className="max-h-[var(--radix-popover-content-available-height)] w-80 max-w-[calc(100vw-1.5rem)] overflow-auto rounded-xl p-4 shadow-lg">
        <ScoreDetails clip={clip} hookLabel={hookLabel} />
      </PopoverContent>
    </Popover>
  );
}

export function ClipFocus({ clip, taskId, index, total, busy, editable, onNavigate, onClose, onDownload, onDelete, onReview, reviewing, hookTypeLabel, actions, children }: {
  clip: WallClip | null;
  taskId: string;
  index: number;
  total: number;
  busy: boolean;
  editable: boolean;
  onNavigate: (delta: number) => void;
  onClose: () => void;
  onDownload: () => void;
  onDelete?: () => void;
  onReview?: (status: "kept" | "skipped") => void;
  reviewing?: boolean;
  hookTypeLabel: (hookType: string | null) => string;
  /** Extra footer actions for the focused clip (e.g. publishing). */
  actions?: React.ReactNode;
  /** Extra detail content rendered below the transcript. */
  children?: React.ReactNode;
}) {
  const t = useTranslations("task");
  const moments = clip ? sourceMoments(clip) : null;
  const meta = clip?.workflow_meta;
  const why = clip && whyPicked(clip);
  useEffect(() => {
    if (!clip || total < 2) return;
    const onKey = (event: KeyboardEvent) => {
      if (document.querySelector("[data-slot=sheet-content]")) return;
      if (event.defaultPrevented || event.isComposing || event.metaKey || event.altKey || event.ctrlKey) return;
      if (event.target instanceof Element && event.target.closest(
        "input, textarea, select, video, [contenteditable], [role=slider], [role=checkbox], [role=switch], [role=combobox], [role=listbox], [role=menu], [role=dialog]:not([data-clip-focus])",
      )) return;
      if (event.key === "ArrowRight" || event.key === "j") { event.preventDefault(); onNavigate(1); }
      if (event.key === "ArrowLeft" || event.key === "k") { event.preventDefault(); onNavigate(-1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [clip, onNavigate, total]);

  return (
    <Dialog open={clip !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent data-clip-focus className="max-h-[92dvh] max-w-5xl gap-0 overflow-hidden p-0 md:grid-cols-[auto_minmax(0,1fr)] max-md:[&>button]:bg-black/70 max-md:[&>button]:text-white">
        {clip && (
          <>
            <div className="relative flex items-center justify-center bg-stone-950 p-3 md:p-4">
              <DynamicVideoPlayer
                key={clip.media_version ?? clip.id}
                src={getClipUrl(clip.video_url, clip.media_version ?? clip.filename)}
                poster={clip.thumbnail_url ? getClipUrl(clip.thumbnail_url) : undefined}
                autoPlay
                className="max-h-[43dvh] max-w-[calc(100vw-4rem)] md:max-h-[75dvh] md:max-w-[min(50vw,36rem)]"
              />
            </div>
            <div key={clip.id} className="flex min-h-0 min-w-0 flex-col overflow-y-auto">
              {onReview && (
                <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b bg-background px-4 py-3 md:pr-12">
                  <Button size="sm" disabled={reviewing} aria-pressed={clip.review_status === "kept"} onClick={() => onReview("kept")}>
                    <Heart className={cn("size-4", clip.review_status === "kept" && "fill-current")} />{t("review.keep")}
                  </Button>
                  <Button size="sm" variant="outline" disabled={reviewing} aria-pressed={clip.review_status === "skipped"} onClick={() => onReview("skipped")}>
                    <SkipForward />{t("review.skip")}
                  </Button>
                  <Button size="sm" variant="ghost" asChild>
                    <Link href={`/tasks/${taskId}/edit?clip=${clip.id}`}><Scissors />{t(draftAction(clip) ?? "edit")}</Link>
                  </Button>
                </div>
              )}
              {total > 1 && (
                <div className="flex items-center justify-between gap-2 border-b px-5 py-3 pr-12 text-xs text-muted-foreground">
                  <span className="tabular-nums">{t("position", { current: index + 1, total })}</span>
                  <div className="flex items-center gap-1">
                    <Button size="icon-sm" variant="ghost" onClick={() => onNavigate(-1)} aria-label={t("previous")}><ChevronLeft className="size-4" /></Button>
                    <Button size="icon-sm" variant="ghost" onClick={() => onNavigate(1)} aria-label={t("next")}><ChevronRight className="size-4" /></Button>
                  </div>
                </div>
              )}
              <div className={cn("space-y-5 p-5", total === 1 && "md:pt-10")}>
                <div>
                  {isPart(clip) && (
                    <p className="mb-1 text-xs font-medium tabular-nums text-muted-foreground">
                      {meta?.part_count ? t("partOf", { n: clip.part_number, total: meta.part_count }) : t("partLabel", { n: clip.part_number })}
                    </p>
                  )}
                  <DialogTitle className="font-display text-xl font-bold leading-tight">{clipTitle(clip, t)}</DialogTitle>
                  <DialogDescription className="mt-1 tabular-nums">
                    {formatClipDuration(clip.duration)}
                    {!moments && clip.start_time && <> · {t("sourceMoment", { time: clip.start_time })}</>}
                  </DialogDescription>
                </div>

                {isPart(clip) && (meta?.delivers || meta?.ends_on) && (
                  <section className="space-y-1.5 text-sm">
                    {meta.delivers && <p>{meta.delivers}</p>}
                    {meta.ends_on && <p className="text-muted-foreground">{t("endsOn", { text: meta.ends_on })}</p>}
                  </section>
                )}

                {moments && (
                  <section>
                    <h3 className="text-xs font-medium text-muted-foreground">{t("sourceMoments")}</h3>
                    <ol className="mt-1.5 flex flex-wrap gap-1.5 text-xs tabular-nums">
                      {moments.map(([start, end], i) => (
                        <li key={`${start}-${i}`} className="rounded-md bg-muted px-2 py-1">{sourceTimestamp(start)} – {sourceTimestamp(end)}</li>
                      ))}
                    </ol>
                  </section>
                )}

                {why && (
                  <section className="space-y-1">
                    <h3 className="text-xs font-medium text-muted-foreground">{t("review.why")}</h3>
                    <p className="text-sm leading-relaxed">{why}</p>
                  </section>
                )}
                {showsScore(clip) && (
                  <details key={clip.id} className="text-sm">
                    <summary className="cursor-pointer text-xs text-muted-foreground">
                      <span className="font-semibold tabular-nums text-foreground">{t("virality")} {clip.virality_score}/100</span> · {t("review.details")}
                    </summary>
                    <div className="@container mt-3">
                      <ScoreDetails clip={clip} hookLabel={hookTypeLabel(clip.hook_type)} />
                    </div>
                  </details>
                )}

                {clip.text && <TranscriptPreview text={clip.text} clipTitle={clipTitle(clip, t)} />}
                {children}
              </div>
              <div className="mt-auto flex flex-wrap items-center gap-2 border-t bg-muted/30 px-5 py-3">
                <Button size="sm" onClick={onDownload} disabled={busy}>
                  {busy ? <Loader2 className="size-4 animate-spin" /> : <Download className="size-4" />}{t("download")}
                </Button>
                {editable && !onReview && (
                  <Button size="sm" variant="outline" asChild>
                    <Link href={`/tasks/${taskId}/edit?clip=${clip.id}`}><Scissors className="size-4" />{t(draftAction(clip) ?? "openInEditor")}</Link>
                  </Button>
                )}
                {actions}
                {onDelete && (
                  <Button size="sm" variant="ghost" className="ml-auto text-muted-foreground hover:bg-destructive/10 hover:text-destructive" onClick={onDelete}>
                    <Trash2 className="size-4" />{t("delete")}
                  </Button>
                )}
              </div>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Pipeline steps, the share of the progress bar each one covers, and the hue its glow takes. */
const STEPS = [
  { id: "fetching", until: 20, hue: 245 },
  { id: "transcribing", until: 45, hue: 305 },
  { id: "finding", until: 65, hue: 80 },
  { id: "rendering", until: 100, hue: 25 },
] as const;

function activeStep(status: string, progress: number, message: string) {
  if (status === "queued") return -1;
  if (isDownloadRecovery(message)) return 0;
  const text = message.toLowerCase();
  // Workflow planning ("Mapping the story...", "Finding where '<topic>' comes up..."), checked
  // first: the quoted topic is the user's own words and may say anything.
  if (/^(reading|mapping|planning|picking|choosing|writing|checking|finding where)\b/.test(text)) return 2;
  if (/render|creating (clip|part|recap|trailer)|clip \d|saving/.test(text)) return 3;
  if (/analy|moment|segment|ai /.test(text)) return 2;
  if (/transcri/.test(text)) return 1;
  if (/download|fetch|preparing/.test(text)) return 0;
  const byProgress = STEPS.findIndex((step) => progress < step.until);
  return byProgress === -1 ? STEPS.length - 1 : byProgress;
}

/** "Creating clip 3/5..." or "Creating part 2/4..." → { current, total } */
export function clipProgressFromMessage(message: string) {
  // A topic search message quotes the user's topic, which could look like a counter.
  if (/^finding where/i.test(message)) return null;
  const match = /(?:clip|part|recap|trailer) (\d+)\s*\/\s*(\d+)/i.exec(message);
  return match ? { current: Number(match[1]), total: Number(match[2]) } : null;
}

function stepHue(step: number) {
  return step < 0 ? 270 : STEPS[Math.min(step, STEPS.length - 1)].hue;
}

/** Seconds since `since`, ticking every few seconds. */
function useElapsed(since: number | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since === undefined) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, [since]);
  return since === undefined ? 0 : Math.max(0, (now - since) / 1000);
}

/** The estimator's phase: step 2 also covers downloading the picked segments, the longest wait of a YouTube run. */
function etaPhase(step: number, message: string): EtaPhase {
  if (step >= 3) return "render";
  if (step === 2) return /selected segments/i.test(message) ? "sections" : "find";
  return step === 1 ? "transcribe" : "fetch";
}

/**
 * When the current phase (or clip) started, and the seconds per clip measured
 * so far. `initialSince` dates the phase the page opens on.
 */
function usePhaseClock(key: string, clip: number | undefined, initialSince: number | undefined) {
  const [clock, setClock] = useState(() => {
    const since = Math.min(initialSince ?? Date.now(), Date.now());
    return { key, since, firstClip: clip === undefined ? null : { clip, at: since }, perClip: null as number | null };
  });
  useEffect(() => {
    setClock((prev) => {
      if (prev.key === key) return prev;
      const at = Date.now();
      if (clip === undefined) return { ...prev, key, since: at };
      if (!prev.firstClip || clip < prev.firstClip.clip) return { key, since: at, firstClip: { clip, at }, perClip: prev.perClip };
      const done = clip - prev.firstClip.clip;
      return { ...prev, key, since: at, perClip: done > 0 ? (at - prev.firstClip.at) / 1000 / done : prev.perClip };
    });
  }, [key, clip]);
  return clock;
}

export const ProcessingPanel = memo(function ProcessingPanel({ status, progress, message, phaseSince, sourceSeconds, upload = false, outputs, remainingSeconds, clipProgress, workflow = "highlights" }: {
  status: string;
  progress: number;
  message: string;
  /** Relabels the steps and the counter for what the generation makes. */
  workflow?: Workflow;
  /** Epoch ms the current progress message was set (the task's updated_at); dates the phase the page opens on. */
  phaseSince?: number;
  /** Source length, which most phases scale with. */
  sourceSeconds?: number | null;
  /** Uploaded file: no segment download after analysis. */
  upload?: boolean;
  /** Outputs the run is expected to make, until the render counter says. */
  outputs?: number;
  /** Overrides the estimate (landing demo). */
  remainingSeconds?: number;
  /** Overrides parsing "clip x/y" out of the message. */
  clipProgress?: { current: number; total: number } | null;
}) {
  const t = useTranslations("task");
  const [delayMessage] = useState(() => DELAY_MESSAGE_KEYS[Math.floor(Math.random() * DELAY_MESSAGE_KEYS.length)]);
  const recovery = status === "processing" && isDownloadRecovery(message);
  const step = activeStep(status, progress, message);
  const clip = clipProgress === undefined ? clipProgressFromMessage(message) : clipProgress;
  const phase = etaPhase(step, message);
  const currentClip = phase === "render" ? clip?.current ?? 1 : undefined;
  const clock = usePhaseClock(`${status}:${phase}:${currentClip ?? ""}`, currentClip, phaseSince);
  const phaseElapsed = useElapsed(remainingSeconds === undefined ? clock.since : undefined);
  const etaInput = {
    phase,
    phaseElapsed,
    sourceSeconds,
    upload,
    workflow,
    outputs: clip?.total ?? outputs ?? 1,
    currentClip,
    observedSecondsPerClip: clock.perClip,
  };
  const remaining = remainingSeconds ?? estimateRemainingSeconds(etaInput);
  function timeLeftLabel() {
    if (recovery) return t("recovery.heading");
    if (status === "queued") return t("eta.queued");
    if (remainingSeconds === undefined) {
      if (!message) return t("eta.estimating");
      if (/^downloading\b/i.test(message) && isDownloadOverdue(etaInput)) return t("eta.stillDownloading");
      if (workflow === "series" && !upload && phase !== "render") {
        return t("eta.minuteRange", seriesEtaRange(remaining));
      }
    }
    return remaining < 50 ? t("eta.underMinute")
      : t("eta.minutes", { count: Math.max(1, Math.round(remaining / 60)) });
  }
  return (
    <section className="relative isolate" aria-live="polite">
      <div aria-hidden className="pointer-events-none absolute inset-x-0 -inset-y-16 -z-10 overflow-hidden [mask-image:radial-gradient(60%_70%_at_30%_50%,black,transparent)]">
        <div className="aura-blob absolute -top-10 left-[-5%] h-72 w-[60%] rounded-full opacity-45 blur-3xl"
          style={{ background: `radial-gradient(circle at 40% 50%, oklch(0.87 0.06 ${stepHue(step)}), transparent 65%)` }} />
      </div>
      <div className="flex items-baseline justify-between gap-6">
        <p className="font-display text-2xl font-bold tracking-tight tabular-nums">{timeLeftLabel()}</p>
        {clip && !SINGLE_OUTPUT.has(workflow) && <p className="text-sm tabular-nums text-muted-foreground">{workflow === "series" ? t("partOf", { n: clip.current, total: clip.total }) : t("clipOf", clip)}</p>}
      </div>
      {recovery && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/5 px-3 py-2.5 text-sm" role="status" aria-label={t("recovery.heading")}>
          <Loader2 aria-hidden className="mt-0.5 size-4 shrink-0 animate-spin text-amber-700 dark:text-amber-400" />
          <p>{t(`recovery.messages.${delayMessage}`)}</p>
        </div>
      )}
      <div className="mt-4 h-2 rounded-full bg-stone-200/60 dark:bg-stone-800/60" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} aria-label={t("percentComplete", { progress })}>
        <div className="metal-flow h-full rounded-full transition-[width] duration-700 ease-out" style={{ width: `${Math.max(progress, 1)}%` }} />
      </div>
      <ol className="mt-2.5 grid text-xs" style={{ gridTemplateColumns: STEPS.map((s, i) => `${s.until - (i ? STEPS[i - 1].until : 0)}fr`).join(" ") }}>
        {STEPS.map((s, i) => (
          <li key={s.id} className={cn("flex items-center gap-1 truncate pr-2", i < step ? "text-foreground/60" : i === step ? "font-medium text-foreground" : "text-foreground/35")}>
            {i < step && <Check className="size-3 shrink-0" />}
            <span className="truncate">{stepLabel(t, workflow, s.id)}</span>
          </li>
        ))}
      </ol>
      <p className="mt-3 text-xs text-muted-foreground">{t("leavePage")}</p>
    </section>
  );
});

function stepLabel(t: TaskT, workflow: Workflow, step: (typeof STEPS)[number]["id"]) {
  const key = `stepsByWorkflow.${workflow}.${step}`;
  return t.has(key) ? t(key) : t(`steps.${step}`);
}

/** The clip grid while processing: finished clips, then 9:16 placeholders for the rest. */
export function ProcessingSlots({ status, progress, message, total, className, children }: {
  status: string;
  progress: number;
  message: string;
  total: number;
  className?: string;
  children: React.ReactNode[];
}) {
  const empty = Math.max(0, total - children.length);
  const hue = stepHue(activeStep(status, progress, message));
  return (
    <div className={cn("grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5", className)}>
      {children}
      {Array.from({ length: empty }, (_, i) => (
        <div key={`slot-${i}`} aria-hidden className="animate-rise" style={{ animationDelay: `${i * 60}ms` }}>
          <div className="relative aspect-[9/16] overflow-hidden rounded-xl bg-stone-100/70 ring-1 ring-black/[0.04] dark:bg-stone-900/60 dark:ring-white/5">
            {i === 0 && (
              <span className="absolute inset-[-30%] opacity-40 blur-2xl transition-[background] duration-1000"
                style={{ background: `radial-gradient(circle at 50% 60%, oklch(0.87 0.05 ${hue}), transparent 60%)` }} />
            )}
          </div>
          <div className="mt-2.5 space-y-1.5 px-0.5">
            <div className="h-3 w-4/5 rounded bg-muted" />
            <div className="h-2.5 w-2/5 rounded bg-muted/70" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function EmptyState({ icon, title, body, tone, children }: { icon: React.ReactNode; title: string; body: string; tone?: "error"; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center rounded-2xl border border-dashed px-6 py-16 text-center">
      <span className={cn("flex size-14 items-center justify-center rounded-2xl", tone === "error" ? "bg-destructive/10 text-destructive" : "bg-muted text-muted-foreground")}>{icon}</span>
      <h2 className="mt-4 text-lg font-semibold">{title}</h2>
      <p className="mt-1 max-w-md text-sm text-muted-foreground">{body}</p>
      {children && <div className="mt-6 flex gap-2">{children}</div>}
    </div>
  );
}
