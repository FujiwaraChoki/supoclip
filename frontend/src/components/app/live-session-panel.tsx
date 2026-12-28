"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { LoadingIcon } from "@/components/icons";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type LiveTaskInfo = {
  platform?: string;
  channel?: string;
  channel_url?: string;
  final?: boolean;
  session_id?: string;
  part_number?: number;
};

export type LiveSessionPart = {
  part_number: number;
  task_id: string | null;
  start_seconds: number;
  end_seconds: number;
  task_status: string | null;
  clips_count: number;
};

export type LiveSessionInfo = {
  id: string;
  platform: string;
  channel: string | null;
  title: string | null;
  status: "active" | "ended" | "stopped" | "failed";
  stop_reason: string | null;
  covered_until_seconds: number;
  parts_created: number;
  next_check_at: string | null;
  stream_started_at?: string | null;
  interval_seconds: number;
  /** `recording`: a whole video over the plan's limit, clipped in parts (not live). */
  kind?: "live" | "recording";
  parts_total?: number;
  parts?: LiveSessionPart[];
  part_number?: number;
};

const REFRESH_MS = 60_000;

/** A continuous live clipping session, or a whole video clipped in parts, on the task page of any of its parts. */
export function LiveSessionPanel({ taskId, session: initial, readOnly }: {
  taskId: string;
  session: LiveSessionInfo;
  readOnly?: boolean;
}) {
  const t = useTranslations("task.liveSession");
  const [session, setSession] = useState<LiveSessionInfo>(initial);
  const [stopping, setStopping] = useState(false);
  useEffect(() => setSession(initial), [initial]);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(`/api/live-sessions/${session.id}`, { cache: "no-cache" });
      if (response.ok) setSession({ ...(await response.json()), part_number: session.part_number });
    } catch {
      // A missed refresh keeps the last state on screen; the next one tries again.
    }
  }, [session.id, session.part_number]);

  useEffect(() => {
    if (session.status !== "active") return;
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      void refresh();
    }, REFRESH_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh, session.status]);

  const stop = async () => {
    setStopping(true);
    try {
      const response = await fetch(`/api/live-sessions/${session.id}/stop`, { method: "POST" });
      if (!response.ok) throw new Error(String(response.status));
      setSession({ ...(await response.json()), part_number: session.part_number });
      toast.success(t(session.kind === "recording" ? "recording.stopped" : "stopped"));
    } catch {
      toast.error(t("stopFailed"));
    } finally {
      setStopping(false);
    }
  };

  const active = session.status === "active";
  const recording = session.kind === "recording";
  const channel = session.channel || session.title || t("thisStream");
  const next = session.next_check_at ? new Date(session.next_check_at) : null;
  const total = session.parts_total ?? session.parts_created;
  const detail = recording
    ? active
      ? t("recording.progress", { created: session.parts_created, total })
      : session.stop_reason ? t(`recording.stopReason.${session.stop_reason}`) : null
    : active
      ? next && next.getTime() > Date.now()
        ? t("nextPart", { time: next.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })
        : t("nextPartSoon")
      : session.stop_reason ? t(`stopReason.${session.stop_reason}`) : null;
  const title = recording
    // The video's own title is the page heading; repeating it here would push the progress off the line.
    ? t(active ? "recording.title" : "recording.titleDone", { total })
    : t(active ? "title" : "titleStopped", { channel });
  const parts = session.parts ?? [];

  return (
    <section
      data-testid="live-session-panel"
      data-kind={recording ? "recording" : "live"}
      data-tour={recording ? undefined : "live-session"}
      className="mb-6 rounded-xl border px-4 py-3 text-sm"
    >
      <div className="flex items-center gap-2">
        <span aria-hidden className={cn("size-2 shrink-0 rounded-full", active ? (recording ? "bg-brand" : "bg-red-500") : "bg-muted-foreground/40")} />
        <p className="min-w-0 truncate">
          <span className="font-medium">{title}</span>
          {detail && <span className="text-muted-foreground"> · {detail}</span>}
        </p>
        {active && !readOnly && (
          <Button type="button" size="sm" variant="ghost" className="ml-auto h-7 px-2" onClick={() => void stop()} disabled={stopping}>
            {stopping ? <LoadingIcon className="size-3.5 animate-spin" /> : null}
            {t(recording ? "recording.stop" : "stop")}
          </Button>
        )}
      </div>
      {parts.length > 1 && (
        <div className="mt-1.5 flex flex-wrap items-baseline gap-x-3 gap-y-1 pl-4 text-muted-foreground">
        <span>{t(recording ? "recording.parts" : "partsSoFar")}</span>
        <ol aria-label={t(recording ? "recording.partsLabel" : "partsLabel")} className="contents">
          {parts.map((part) => {
            const label = t("part", { number: part.part_number });
            const current = part.task_id === taskId;
            return (
              <li key={part.part_number}>
                {part.task_id && !current
                  ? <Link href={`/tasks/${part.task_id}`} className="hover:text-foreground hover:underline">{label}</Link>
                  : <span aria-current={current ? "page" : undefined} className={cn(current && "font-medium text-foreground")}>{label}</span>}
              </li>
            );
          })}
        </ol>
        </div>
      )}
    </section>
  );
}
