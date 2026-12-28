"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { X } from "lucide-react";
import { toast } from "sonner";

import { PebbleIcon } from "@/components/agent/agent-mark";
import { useAgentStatus } from "@/hooks/use-agent-status";

type Memory = { id: string; note: string };

async function fetchMemories(): Promise<Memory[]> {
  const response = await fetch("/api/agent/memories", { cache: "no-store" });
  if (!response.ok) throw new Error(String(response.status));
  return ((await response.json()) as { memories: Memory[] }).memories;
}

/** Settings → Chat: what the agent remembers between chats. Only for people who can use it. */
export function ChatSettings({ Section }: {
  Section: (props: { id?: string; icon: React.ReactNode; title: string; description: string; children: React.ReactNode }) => React.ReactNode;
}) {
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
    <Section id="chat" icon={<PebbleIcon className="size-4" />} title={t("title")} description={t("description")}>
      {memories && memories.length > 0 ? (
        <ul className="space-y-1.5">
          {memories.map((memory) => (
            <li key={memory.id} className="group flex items-start gap-2 rounded-lg bg-muted/50 px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">{memory.note}</span>
              <button type="button" onClick={() => void forget(memory.id)} aria-label={t("forget")} className="text-muted-foreground opacity-60 transition-opacity hover:text-foreground group-hover:opacity-100">
                <X className="size-3.5" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs italic text-muted-foreground">{t("memoryEmpty")}</p>
      )}
    </Section>
  );
}
