"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { AgentHome } from "@/components/agent/agent-home";
import { useAgentStatus } from "@/hooks/use-agent-status";
import { agentOffered } from "@/lib/agent";

/** The Chat tab: start a chat with the agent, or go back to one. */
export default function ChatPage() {
  const router = useRouter();
  const status = useAgentStatus();
  // Switched off for this platform, or not set up on this server: there is nothing here.
  const missing = Boolean(status) && !agentOffered(status);
  useEffect(() => {
    if (missing) router.replace("/");
  }, [missing, router]);
  return missing ? null : <AgentHome />;
}
