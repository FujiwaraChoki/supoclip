"use client";

import { memo } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { CheckIcon, LoadingIcon, WarningIcon } from "@/components/icons";
import { ClipCover } from "@/components/app/clip-cover";
import { StatusBadge, ACTIVE_TASK_STATUSES } from "@/components/app/status-badge";
import { VIDEO_SOURCE_LABELS, videoSourceKind } from "@/components/video-source-icon";
import { coverClipUrl, coverThumbnailUrl, timeAgoLabel, type GenerationSummary } from "@/lib/generations";
import { cn } from "@/lib/utils";
import { SCORED, taskWorkflow } from "@/lib/workflows";

export const GenerationCard = memo(function GenerationCard({ generation, selected, onToggle, onToggleId, selectionDisabled, className }: {
  generation: GenerationSummary;
  selected?: boolean;
  onToggle?: () => void;
  /** Stable id-based toggle callback so memoized grids avoid re-rendering every card on selection change. */
  onToggleId?: (id: string) => void;
  selectionDisabled?: boolean;
  className?: string;
}) {
  const t = useTranslations("library");
  const locale = useLocale();
  const active = ACTIVE_TASK_STATUSES.includes(generation.status);
  const failed = generation.status === "error";
  const selectable = Boolean(onToggle || onToggleId);
  const handleToggle = () => {
    if (onToggleId) onToggleId(generation.id);
    else onToggle?.();
  };
  const source = videoSourceKind(generation.source_type);
  const workflow = taskWorkflow(generation);
  const outputs = workflow === "highlights"
    ? t("card.clips", { count: generation.clips_count })
    : t(`card.workflow.${workflow}`, { count: generation.part_count ?? generation.clips_count });

  return (
    <div className={cn("group relative rounded-2xl [content-visibility:auto] [contain-intrinsic-size:auto_240px_320px]", className)}>
      <Link href={`/tasks/${generation.id}`} className="block rounded-2xl focus-visible:-outline-offset-2 focus-visible:[&_h3]:underline">
        <ClipCover
          src={coverClipUrl(generation)}
          poster={coverThumbnailUrl(generation)}
          className={cn(
            "aspect-[3/4] rounded-xl ring-1 ring-black/10 dark:ring-white/10",
            selected && "after:pointer-events-none after:absolute after:inset-0 after:rounded-[inherit] after:ring-[3px] after:ring-inset after:ring-foreground",
          )}
        >
          {active && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/60 text-white">
              <LoadingIcon className="size-5 animate-spin" aria-hidden />
              <span className="text-xs font-medium">{generation.status === "queued" ? t("card.queued") : workflow === "highlights" ? t("card.finding") : t(`card.findingByWorkflow.${workflow}`)}</span>
              <div className="progress-sheen relative mt-1 h-0.5 w-24 overflow-hidden rounded-full bg-white/20" />
            </div>
          )}
          {failed && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/70 text-white">
              <WarningIcon className="size-5 text-white" aria-hidden />
              <span className="text-xs font-medium">{t("card.needsAttention")}</span>
            </div>
          )}
          {SCORED.has(workflow) && generation.top_virality_score ? (
            <span className="absolute right-2.5 top-2.5 rounded-md bg-black/55 px-2 py-0.5 text-xs font-semibold tabular-nums text-white backdrop-blur-sm">
              {Math.round(generation.top_virality_score)}
            </span>
          ) : null}
        </ClipCover>
        <div className="mt-3 space-y-1.5 px-0.5">
          <h3 className="line-clamp-2 break-words text-[15px] font-semibold leading-5 tracking-[-0.02em] underline-offset-2 group-hover:underline">{generation.source_title ?? ""}</h3>
          <p className="text-xs tabular-nums text-muted-foreground">
            {[
              generation.clips_count > 0 ? outputs : null,
              source === "upload" ? t("card.upload") : VIDEO_SOURCE_LABELS[source],
              timeAgoLabel(generation.created_at, locale),
            ].filter(Boolean).join(" · ")}
          </p>
          {/* Working and failed generations say so on the cover; finished ones need no label. */}
          {generation.status !== "completed" && !active && !failed && <StatusBadge status={generation.status} />}
        </div>
      </Link>
      {selectable && (
        <button
          type="button"
          role="checkbox"
          aria-checked={Boolean(selected)}
          aria-label={selected ? t("card.deselect", { title: generation.source_title ?? "" }) : t("card.select", { title: generation.source_title ?? "" })}
          disabled={selectionDisabled}
          onClick={handleToggle}
          className={cn(
            "absolute left-1 top-1 z-10 flex size-10 items-center justify-center rounded-lg transition-opacity",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-black/40",
            selected ? "opacity-100" : "opacity-100 md:opacity-0 md:group-hover:opacity-100 md:focus-within:opacity-100",
            "disabled:cursor-not-allowed disabled:opacity-40",
          )}
        >
          <span
            aria-hidden
            className={cn(
              "flex size-6 items-center justify-center rounded-[7px] border-2 border-white shadow-[0_1px_3px_rgba(0,0,0,0.45)]",
              selected ? "bg-white text-black" : "bg-black/50 hover:bg-black/80",
            )}
          >
            <CheckIcon className={cn("size-3.5", selected ? "opacity-100" : "opacity-0")} />
          </span>
        </button>
      )}
    </div>
  );
});
