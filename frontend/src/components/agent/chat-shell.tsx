"use client";

import { useEffect } from "react";
import { usePathname } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { AppShell } from "@/components/app/app-shell";
import { useAgentStatus } from "@/hooks/use-agent-status";
import { agentKeys, type AgentStatus } from "@/lib/agent";
import { CHAT_OPENED, recordChatMove } from "@/lib/chat-move";

/** The frame around every Chat page. Opening it once means nobody has to be told where the agent is. */
export function ChatShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const opened = useAgentStatus()?.chat_opened;
  useEffect(() => {
    if (opened !== false) return;
    recordChatMove(CHAT_OPENED);
    queryClient.setQueryData<AgentStatus | null>(agentKeys.status, (current) => (current ? { ...current, chat_opened: true, chat_move: null } : current));
  }, [opened, queryClient]);
  // The tour belongs to the list of chats: going into one leaves it.
  return <AppShell tour={{ busy: pathname !== "/agent" }}>{children}</AppShell>;
}
