"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { Clapperboard, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

interface ResolveStatus {
  enabled: boolean;
  available: boolean;
  project?: string;
  database?: string;
  error?: string;
}

let statusRequest: Promise<ResolveStatus> | null = null;
const OFF: ResolveStatus = { enabled: false, available: false };
const POLL_MS = 5000;
const MAX_POLLS = 240; // about 20 minutes of preparation

/** One status check per page load; refreshed right before each send. */
export function loadResolveStatus(refresh = false): Promise<ResolveStatus> {
  if (!statusRequest || refresh) {
    statusRequest = fetch("/api/resolve/status", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : OFF))
      .catch(() => OFF);
  }
  return statusRequest;
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Sends clean clips with editable per-word Text+ captions into DaVinci Resolve.
 * Clips that still need preparing are prepared first; progress shows in a toast.
 * Hidden when the feature is off.
 */
export function SendToResolveButton({ taskId, clipIds, compact = false }: { taskId: string; clipIds?: string[]; compact?: boolean }) {
  const t = useTranslations("resolve");
  const [status, setStatus] = useState<ResolveStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    void loadResolveStatus().then((value) => live && setStatus(value));
    return () => {
      live = false;
    };
  }, []);

  if (!status?.enabled) return null;

  const send = async () => {
    setBusy(true);
    const toastId = toast.loading(t("starting"));
    try {
      const fresh = await loadResolveStatus(true);
      setStatus(fresh);
      if (!fresh.available) {
        toast.error(fresh.error || t("unavailable"), { id: toastId });
        return;
      }
      for (let attempt = 0; attempt < MAX_POLLS; attempt++) {
        const response = await fetch(`/api/resolve/tasks/${encodeURIComponent(taskId)}/send`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(clipIds?.length ? { clip_ids: clipIds } : {}),
        });
        const body = await response.json().catch(() => ({}));
        if (response.status === 202) {
          toast.loading(t("preparing", { ready: body.ready ?? 0, total: body.total ?? 0 }), { id: toastId });
          await wait(POLL_MS);
          continue;
        }
        if (!response.ok) {
          toast.error(String(body.detail ?? t("failed")), { id: toastId });
          return;
        }
        toast.success(t("sent", { count: body.sent ?? 0, project: body.project ?? "", timeline: body.timeline ?? "" }), { id: toastId });
        return;
      }
      toast.error(t("timeout"), { id: toastId });
    } catch {
      toast.error(t("failed"), { id: toastId });
    } finally {
      setBusy(false);
    }
  };

  const label = clipIds?.length ? t("sendClip") : t("sendAll");
  const where = [status.project, status.database].filter(Boolean).join(" · ");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="sm" variant="outline" className={compact ? "h-8 rounded-lg" : "h-9 rounded-lg"} disabled={busy} aria-label={label} onClick={() => void send()}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : <Clapperboard className="size-4" />}
          {!compact && <span className="hidden sm:inline">{label}</span>}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{status.available ? t("hint", { project: where }) : t("closedHint")}</TooltipContent>
    </Tooltip>
  );
}
