"use client";

import { useCallback, useEffect, useRef } from "react";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";

import { useSession } from "@/lib/auth-client";
import {
  applyEvent, fetchLearning, learningKeys, NO_LEARNING, sayWatching, type LearningAccess, type LearningEvent, type LearningRun,
} from "@/lib/style-learning";
import { createTraceId } from "@/lib/trace-fetch";

const EVENTS = ["run", "clip", "note", "step"] as const;
type Listener = (event: LearningEvent) => void;

/** The open stream of a run. Everybody on the page shares it: the sidebar, the learning screen, the page itself. */
type Stream = { listeners: Set<Listener>; recent: { id: string; event: LearningEvent }[]; close: () => void };
const streams = new Map<string, Stream>();
/** This tab, for the API. */
const TAB = createTraceId();
/** The API forgets a tab after 40 s. */
const WATCHING_MS = 15_000;

const isAfter = (a: string, b: string) => {
  const [x, y] = [a, b].map((id) => id.split("-").map(Number));
  return x[0] !== y[0] ? x[0] > y[0] : (x[1] ?? 0) > (y[1] ?? 0);
};

/** An answer that was on its way while events came in is older than what the page knows: it gets them again. */
function catchUp(access: LearningAccess): LearningAccess {
  const stream = access.run && streams.get(access.run.id);
  if (!stream) return access;
  return stream.recent.filter(({ id }) => isAfter(id, access.after))
    .reduce((now, { id, event }) => ({ ...now, run: now.run && applyEvent(now.run, event), after: id }), access);
}

function openStream(client: QueryClient, user: string | undefined, run: string): Stream {
  const key = learningKeys.of(user);
  const stream: Stream = { listeners: new Set(), recent: [], close: () => {} };
  let source: EventSource;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;
  const connect = () => {
    const after = client.getQueryData<LearningAccess>(key)?.after ?? NO_LEARNING.after;
    // The browser reconnects by itself and sends the last id it saw.
    source = new EventSource(`/api/style-learning/runs/${encodeURIComponent(run)}/events?after=${encodeURIComponent(after)}`);
    for (const type of EVENTS) {
      source.addEventListener(type, (message) => {
        const { data, lastEventId: id } = message as MessageEvent<string>;
        let event: LearningEvent;
        try { event = { type, ...JSON.parse(data) } as LearningEvent; } catch { return; }
        failures = 0;
        if (id) stream.recent = [...stream.recent.slice(-199), { id, event }];
        client.setQueryData<LearningAccess>(key, (old) =>
          old?.run?.id === run ? { ...old, run: applyEvent(old.run, event), after: id || old.after } : old);
        stream.listeners.forEach((listener) => listener(event));
      });
    }
    // A stream closed for good (signed out, a new release): ask again, then listen again, less and less often.
    source.onerror = () => {
      if (source.readyState !== EventSource.CLOSED) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        void client.invalidateQueries({ queryKey: key }).finally(() => { if (streams.get(run) === stream) connect(); });
      }, Math.min(60_000, 1000 * 2 ** failures++));
    };
  };
  // The stream stays open in a hidden tab, so the page says by itself whether somebody can see it.
  const tell = () => { void sayWatching(run, TAB, document.hidden).catch(() => {}); };
  const watching = setInterval(() => { if (!document.hidden) tell(); }, WATCHING_MS);
  document.addEventListener("visibilitychange", tell);
  if (!document.hidden) tell();
  stream.close = () => {
    clearTimeout(timer);
    clearInterval(watching);
    document.removeEventListener("visibilitychange", tell);
    source.close();
    streams.delete(run);
  };
  streams.set(run, stream);
  connect();
  return stream;
}

/**
 * May this account learn from its clips, and the run it has going. One cache for the presets menu, the sidebar and
 * the pages, so they never disagree. `replace` puts in a run another call answered with. `unreachable`: there was no
 * answer, which says nothing about whether the account may.
 */
export function useLearning(): LearningAccess & {
  loading: boolean; unreachable: boolean; refresh: () => Promise<unknown>; replace: (run: LearningRun | null) => void;
} {
  const { data: session } = useSession();
  const client = useQueryClient();
  const user = session?.user?.id;
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: learningKeys.of(user), queryFn: async () => catchUp(await fetchLearning()), enabled: !!user, staleTime: 60_000, retry: 1,
  });
  const replace = useCallback((run: LearningRun | null) => {
    client.setQueryData<LearningAccess>(learningKeys.of(user), (old) => old && { ...old, run });
  }, [client, user]);
  return { ...(data ?? NO_LEARNING), loading: isLoading, unreachable: isError && !data, refresh: refetch, replace };
}

/**
 * Keeps the run in the cache live over SSE, and hands each event to `onEvent` in order. Use it wherever it is needed:
 * a tab opens one stream per run, however many listen. The app shell always does.
 */
export function useLiveLearning(onEvent?: Listener) {
  const client = useQueryClient();
  const { data: session } = useSession();
  const user = session?.user?.id;
  const { run } = useLearning();
  const handler = useRef(onEvent);
  useEffect(() => { handler.current = onEvent; });
  const live = run && (run.status === "adding" || run.status === "learning") ? run.id : null;

  useEffect(() => {
    if (!live) return;
    const stream = streams.get(live) ?? openStream(client, user, live);
    const listener: Listener = (event) => handler.current?.(event);
    stream.listeners.add(listener);
    return () => {
      stream.listeners.delete(listener);
      if (!stream.listeners.size) stream.close();
    };
  }, [client, live, user]);
}
