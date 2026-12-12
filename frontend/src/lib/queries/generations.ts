"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ACTIVE_TASK_STATUSES } from "@/components/app/status-badge";
import { fetchGenerationPage, fetchGenerations, type GenerationPage, type GenerationSummary } from "@/lib/generations";

/** Polling interval while any generation is still processing. */
export const ACTIVE_GENERATIONS_POLL_MS = 5000;
/** Avoid redundant refetches on quick route transitions or window focus blips. */
const GENERATIONS_STALE_MS = 10_000;

export const generationKeys = {
  all: (userId: string) => ["generations", userId] as const,
  // Under `all`, so invalidating a user's generations refreshes the library too.
  library: (userId: string) => ["generations", userId, "library"] as const,
};

function hasActive(generations: GenerationSummary[] | undefined) {
  return Boolean(generations?.some((g) => ACTIVE_TASK_STATUSES.includes(g.status)));
}

/** The signed-in user's newest generations; polls every 5s while one is still processing. */
export function useGenerations(userId: string | undefined) {
  return useQuery({
    queryKey: generationKeys.all(userId ?? ""),
    queryFn: fetchGenerations,
    enabled: Boolean(userId),
    staleTime: GENERATIONS_STALE_MS,
    refetchInterval: (query) => (hasActive(query.state.data) ? ACTIVE_GENERATIONS_POLL_MS : false),
  });
}

/**
 * The whole library, one page at a time (`fetchNextPage` loads older ones). Pages are
 * offsets: a task deleted elsewhere while paging can skip one task until the next refetch,
 * which reloads every loaded page in order from the start.
 */
export function useGenerationLibrary(userId: string | undefined) {
  return useInfiniteQuery({
    queryKey: generationKeys.library(userId ?? ""),
    queryFn: ({ pageParam }) => fetchGenerationPage(pageParam),
    initialPageParam: 0,
    getNextPageParam: (page: GenerationPage) => page.nextOffset ?? undefined,
    enabled: Boolean(userId),
    staleTime: GENERATIONS_STALE_MS,
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) => hasActive(page.generations)) ? ACTIVE_GENERATIONS_POLL_MS : false,
  });
}
