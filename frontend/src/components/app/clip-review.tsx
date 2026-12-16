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
  const [{ focus, filter }, setView] = useState<{
    focus: string | null; filter: boolean; round: string[] | null;
  }>({ focus: null, filter: false, round: null });
  const setFocus = (id: string | null) => setView(current => ({ ...current, focus: id, round: null }));
  const setFilter = (filter: boolean) => setView(current => ({ ...current, filter, round: null }));
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);
  // Background render polling can return a snapshot taken before a review.
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const reviewed = clips.map(clip => Object.hasOwn(decisions, clip.id)
    ? { ...clip, review_status: decisions[clip.id] } : clip);

  const kept = reviewed.filter(clip => clip.review_status === "kept");
  const left = reviewed.filter(clip => !clip.review_status);
  const keptOnly = filter && kept.length > 0;
  const visible = keptOnly ? kept : reviewed;
  const index = visible.findIndex(clip => clip.id === focus);
  const clip = visible[index] ?? null;

  async function decide(id: string, status: Decision, advance = false) {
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
      const hasKept = status === "kept" || kept.some(item => item.id !== id);
      setView(current => {
        // Closing the player or navigating during a slow request takes precedence.
        if (!advance || current.focus !== id) return hasKept ? current : { ...current, filter: false };
        const after = [...visible.slice(index + 1), ...visible.slice(0, index)];
        const round = current.round?.filter(remaining => remaining !== id) ?? null;
        const next = after.find(item => round ? round.includes(item.id) : !item.review_status);
        return {
          focus: next?.id ?? null,
          filter: next ? current.filter : hasKept,
          round: next ? round : null,
        };
      });
    } catch {
      toast.error(t("error"));
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return {
    reviewed, kept, visible, clip, index, saving, keptOnly, setFilter, setFocus, left: left.length,
    start() {
      const round = left.length ? left : reviewed;
      setView({ filter: false, focus: round[0]?.id ?? null, round: round.map(item => item.id) });
    },
    navigate(delta: number) {
      if (visible.length) setView(current => ({
        ...current, focus: visible[(index + delta + visible.length) % visible.length].id,
      }));
    },
    advance(status: Exclude<Decision, null>) {
      if (clip) void decide(clip.id, status, true);
    },
    toggle(item: WallClip) {
      void decide(item.id, item.review_status === "kept" ? null : "kept");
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
    <section className="mb-5 flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-muted/25 p-2" aria-label={t("kept", { count: ids.length })}>
      <div className="flex items-center gap-1">
        <Button size="sm" variant={review.keptOnly ? "ghost" : "secondary"} aria-pressed={!review.keptOnly} onClick={() => review.setFilter(false)}>{t("all")}</Button>
        <Button size="sm" variant={review.keptOnly ? "secondary" : "ghost"} aria-pressed={review.keptOnly} onClick={() => review.setFilter(true)}>
          <Heart className="size-4 fill-rose-500 text-rose-500" />{t("kept", { count: ids.length })}
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="outline" onClick={() => onShare(ids)} disabled={sharing || review.saving}>
          {sharing ? <Loader2 className="animate-spin" /> : <Share2 />}{t("share")}
        </Button>
        <Button size="sm" variant="outline" onClick={() => onDownload(ids)} disabled={downloading || review.saving}>
          {downloading ? <Loader2 className="animate-spin" /> : <Download />}{t("download")}
        </Button>
      </div>
    </section>
  );
}
