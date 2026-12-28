"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { CloseIcon } from "@/components/icons";
import { toast } from "sonner";

import { PageSection } from "@/components/app/page";
import { useAgentStatus } from "@/hooks/use-agent-status";

type Memory = { id: string; note: string };

async function fetchMemories(): Promise<Memory[]> {
  const response = await fetch("/api/agent/memories", { cache: "no-store" });
  if (!response.ok) throw new Error(String(response.status));
  return ((await response.json()) as { memories: Memory[] }).memories;
}

/** Settings → Chat: what the agent remembers between chats. Only for people who can use it. */
export function ChatSettings() {
  const t = useTranslations("agent.settings");
  const queryClient = useQueryClient();
  const available = useAgentStatus()?.available === true;
  const { data: memories } = useQuery({ queryKey: ["agent", "memories"], queryFn: fetchMemories, enabled: available });

  if (!available) return null;

  const forget = async (id: string) => {
    queryClient.setQueryData<Memory[]>(["agent", "memories"], (list) => list?.filter((m) => m.id !== id));
    const response = await fetch(`/api/agent/memories/${id}`, { method: "DELETE" });
    if (!response.ok) {
      toast.error(t("forgetFailed"));
      void queryClient.invalidateQueries({ queryKey: ["agent", "memories"] });
    }
  };

  return (
    <PageSection id="chat" title={t("title")} description={t("description")}>
      {memories && memories.length > 0 ? (
        <ul className="space-y-1.5">
          {memories.map((memory) => (
            <li key={memory.id} className="group flex items-start gap-2 rounded-lg bg-card shadow-surface px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">{memory.note}</span>
              <button type="button" onClick={() => void forget(memory.id)} aria-label={t("forget")} className="text-muted-foreground opacity-60 transition-opacity hover:text-foreground group-hover:opacity-100">
                <CloseIcon className="size-3.5" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">{t("memoryEmpty")}</p>
      )}
    </PageSection>
  );
}
