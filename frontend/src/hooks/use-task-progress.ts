"use client";

import { useEffect, useRef, useState } from "react";

type ProgressEvent = { progress?: number; message?: string; status?: string };

/** Fallback poll cadence while SSE is disconnected/reconnecting. */
export const SSE_DISCONNECTED_RECONCILE_MS = 5_000;
/** Slow safety-net reconcile while SSE is open and idle (avoids redundant 5s polls). */
export const SSE_CONNECTED_SAFETY_RECONCILE_MS = 30_000;

/** SSE is the fast path; reconciliation recovers disconnects, hidden tabs, and missed terminal events. */
export function useTaskProgress<T>({ taskId, active, refresh, onProgress, onClip }: {
  taskId: string;
  active: boolean;
  refresh: () => Promise<unknown>;
  onProgress: (event: ProgressEvent) => void;
  onClip: (clip: T) => void;
}) {
  const callbacks = useRef({ refresh, onProgress, onClip });
  callbacks.current = { refresh, onProgress, onClip };
  const [reconnecting, setReconnecting] = useState(false);

  useEffect(() => {
    if (!active || !taskId) {
      setReconnecting(false);
      return;
    }
    let disposed = false;
    let refreshing = false;
    let sseOpen = false;
    let disconnected = false;
    let refreshAfterReconnect = false;
    let lastActivityAt = Date.now();

    const reconcile = async () => {
      if (disposed || refreshing) return;
      refreshing = true;
      lastActivityAt = Date.now();
      try { await callbacks.current.refresh(); }
      catch { /* Keep retrying; a transport failure is not a failed generation. */ }
      finally {
        refreshing = false;
        if (refreshAfterReconnect) {
          refreshAfterReconnect = false;
          void reconcile();
        }
      }
    };
    const source = new EventSource(`/api/tasks/${taskId}/progress`);
    source.onopen = () => {
      sseOpen = true;
      lastActivityAt = Date.now();
      setReconnecting(false);
      if (disconnected) {
        if (refreshing) refreshAfterReconnect = true;
        else void reconcile();
      }
      disconnected = false;
    };
    source.onerror = () => {
      sseOpen = false;
      disconnected = true;
      setReconnecting(true);
      void reconcile();
      // Leave the source open so the browser reconnects with its retry policy.
    };
    const read = (event: Event) => {
      try {
        const data = JSON.parse((event as MessageEvent<string>).data);
        return data && typeof data === "object" ? data : null;
      } catch { void reconcile(); return null; }
    };
    const progress = (event: Event) => {
      const data = read(event);
      if (!data) return;
      sseOpen = true;
      lastActivityAt = Date.now();
      callbacks.current.onProgress(data);
      if (["completed", "cancelled", "error"].includes(data.status)) void reconcile();
    };
    source.addEventListener("status", progress);
    source.addEventListener("progress", progress);
    source.addEventListener("clip_ready", (event) => {
      const data = read(event);
      if (!data) return;
      sseOpen = true;
      lastActivityAt = Date.now();
      if (data.clip) callbacks.current.onClip(data.clip as T);
    });
    source.addEventListener("close", () => {
      sseOpen = false;
      disconnected = true;
      source.close();
      void reconcile();
    });
    const timer = window.setInterval(() => {
      // Never poll while the tab is backgrounded; visibilitychange reconciles immediately on return.
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      // While SSE is live and active, skip 5s polls and only run a 30s idle safety-net reconcile.
      if (sseOpen && Date.now() - lastActivityAt < SSE_CONNECTED_SAFETY_RECONCILE_MS) return;
      void reconcile();
    }, SSE_DISCONNECTED_RECONCILE_MS);
    const onVisible = () => { if (document.visibilityState === "visible") void reconcile(); };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    return () => {
      disposed = true;
      source.close();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
    };
  }, [taskId, active]);
  return { reconnecting };
}
