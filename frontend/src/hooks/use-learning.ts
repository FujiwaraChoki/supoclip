"use client";

import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { useSession } from "@/lib/auth-client";
import { applyEvent, fetchLearning, learningKeys, NO_LEARNING, type LearningAccess, type LearningEvent } from "@/lib/style-learning";

const EVENTS = ["run", "clip", "note", "step"] as const;

/**
 * May this account learn from its clips, and the run it has going. One cache for the presets menu, the sidebar and
 * the pages, so they never disagree. Only one place listens for live updates: `useLiveLearning`. `unreachable`: there was
 * no answer, which says nothing about whether the account may.
 */
export function useLearning(): LearningAccess & { loading: boolean; unreachable: boolean; refresh: () => Promise<unknown> } {
  const { data: session } = useSession();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: learningKeys.of(session?.user?.id), queryFn: fetchLearning, enabled: !!session?.user?.id, staleTime: 60_000, retry: 1,
  });
  return { ...(data ?? NO_LEARNING), loading: isLoading, unreachable: isError && !data, refresh: refetch };
}

/** Keeps the run in the cache live over SSE, and hands each event to `onEvent` in order. */
export function useLiveLearning(onEvent?: (event: LearningEvent) => void) {
  const client = useQueryClient();
  const { data: session } = useSession();
  const user = session?.user?.id;
  const { run, after } = useLearning();
  const handler = useRef(onEvent);
  useEffect(() => { handler.current = onEvent; });
  const live = run && (run.status === "adding" || run.status === "learning") ? run.id : null;
  const from = useRef(after);
  useEffect(() => { from.current = after; }, [after]);

  useEffect(() => {
    if (!live) return;
    // The browser reconnects by itself and sends the last id it saw.
    const source = new EventSource(`/api/style-learning/runs/${encodeURIComponent(live)}/events?after=${encodeURIComponent(from.current)}`);
    for (const type of EVENTS) {
      source.addEventListener(type, (message) => {
        let event: LearningEvent;
        try { event = { type, ...JSON.parse((message as MessageEvent<string>).data) } as LearningEvent; } catch { return; }
        const id = (message as MessageEvent<string>).lastEventId;
        client.setQueryData<LearningAccess>(learningKeys.of(user), (old) =>
          old?.run?.id === live ? { ...old, run: applyEvent(old.run, event), after: id || old.after } : old);
        handler.current?.(event);
      });
    }
    // A closed stream (signed out, a new release) falls back to asking again.
    source.onerror = () => { if (source.readyState === EventSource.CLOSED) void client.invalidateQueries({ queryKey: learningKeys.of(user) }); };
    return () => source.close();
  }, [client, live, user]);
}
