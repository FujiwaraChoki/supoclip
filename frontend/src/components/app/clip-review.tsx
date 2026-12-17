"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Download, Heart, Loader2, Share2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import type { WallClip } from "./clip-wall";

type Decision = "kept" | "skipped" | null;

/** A review only loads a saved video. Studio preparation begins on Edit. */
export function useClipReview<T extends WallClip>(taskId: string, clips: T[]) {
  const t = useTranslations("task.review");
  const [focus, setFocus] = useState<string | null>(null);
  const [filter, setFilter] = useState(false);
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);
  // Background render polling can return a snapshot taken before a review.
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const reviewed = clips.map(clip => Object.hasOwn(decisions, clip.id)
    ? { ...clip, review_status: decisions[clip.id] } : clip);

  const kept = reviewed.filter(clip => clip.review_status === "kept");
  const keptOnly = filter && kept.length > 0;
  const visible = keptOnly ? kept : reviewed;
  const index = visible.findIndex(clip => clip.id === focus);
  const clip = visible[index] ?? null;

  // Existing "kept" records are selections. Navigating never changes them.
  async function toggle(item: WallClip) {
    const id = item.id;
    const status = item.review_status === "kept" ? null : "kept";
    if (pending.current) return;
    pending.current = true;
    setSaving(true);
    try {
      const response = await fetch(`/api/tasks/${taskId}/clips/${id}/review`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (!response.ok) throw new Error();
      setDecisions(current => ({ ...current, [id]: status }));
      if (!status && kept.length === 1) setFilter(false);
      if (!status && keptOnly) {
        const next = visible[index + 1] ?? visible[index - 1];
        setFocus(current => current === id ? next?.id ?? null : current);
      }
    } catch {
      toast.error(t("error"));
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return {
    reviewed, kept, visible, clip, index, saving, keptOnly, setFilter, setFocus, toggle,
    start() { setFocus(visible[0]?.id ?? null); },
    navigate(delta: number) {
      if (visible.length) setFocus(visible[(index + delta + visible.length) % visible.length].id);
    },
  };
}

export function ReviewBar({ review, downloading, sharing, onDownload, onShare }: {
  review: ReturnType<typeof useClipReview>;
  downloading: boolean;
  sharing: boolean;
  onDownload: (ids: string[]) => void;
  onShare: (ids: string[]) => void;
}) {
  const t = useTranslations("task.review");
  const ids = review.kept.map(item => item.id);
  if (!ids.length) return null;
  return (
    <section className="mb-3 flex flex-wrap items-center justify-between gap-1 rounded-xl bg-muted/60 p-1" aria-label={t("kept", { count: ids.length })}>
      <div className="flex items-center gap-0.5">
        <Button size="sm" className="px-2 text-xs sm:text-sm" variant={review.keptOnly ? "ghost" : "outline"} aria-pressed={!review.keptOnly} onClick={() => review.setFilter(false)}>{t("all")}</Button>
        <Button size="sm" className="px-2 text-xs sm:text-sm" variant={review.keptOnly ? "outline" : "ghost"} aria-pressed={review.keptOnly} onClick={() => review.setFilter(true)}>
          <Heart className="size-4 fill-rose-500 text-rose-500" />{t("kept", { count: ids.length })}
        </Button>
      </div>
      <div className="flex items-center gap-1">
        <Button size="sm" variant="outline" title={t("share")} onClick={() => onShare(ids)} disabled={sharing || review.saving}>
          {sharing ? <Loader2 className="animate-spin" /> : <Share2 />}<span className="max-sm:sr-only">{t("share")}</span>
        </Button>
        <Button size="sm" variant="outline" title={t("download")} onClick={() => onDownload(ids)} disabled={downloading || review.saving}>
          {downloading ? <Loader2 className="animate-spin" /> : <Download />}<span className="max-sm:sr-only">{t("download")}</span>
        </Button>
      </div>
    </section>
  );
}
