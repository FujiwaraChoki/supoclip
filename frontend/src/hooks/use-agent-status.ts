"use client";

import { useQuery } from "@tanstack/react-query";

import { agentKeys, fetchAgentStatus, type AgentStatus } from "@/lib/agent";

/**
 * Whether the signed-in person can use the agent, and what the Chat tab needs to know about them.
 * `undefined` while loading; a failed request counts as unavailable, so Chat stays out of the navigation.
 *
 * A failure is cached as `null` rather than left as a query error: react-query puts an errored
 * query without data back to `pending` whenever another component mounts it, and
 * the app shell asks on every page.
 */
export function useAgentStatus(enabled = true): AgentStatus | null | undefined {
  const { data } = useQuery({
    queryKey: agentKeys.status,
    queryFn: () => fetchAgentStatus().catch(() => null),
    enabled,
    staleTime: 60_000,
  });
  if (!enabled) return null;
  return data;
}
