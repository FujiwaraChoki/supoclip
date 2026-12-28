"use client";

import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { LogOutIcon, MonitorIcon } from "@/components/icons";
import { toast } from "sonner";

import { PageSection } from "@/components/app/page";
import { Button } from "@/components/ui/button";

interface DesktopSession {
  id: string;
  /** "Mac", "Windows", "Linux", or "Computer" when the app didn't say. */
  device: string;
  created_at: string;
  last_used_at: string;
}

async function fetchSessions(): Promise<DesktopSession[]> {
  const response = await fetch("/api/desktop/sessions", { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load desktop sessions: ${response.status}`);
  return ((await response.json()) as { sessions?: DesktopSession[] }).sessions ?? [];
}

/** Computers signed in to the desktop app, each with a way to sign it out. Nothing for people who don't use the app. */
export function DesktopSessions({ userId }: { userId: string }) {
  const t = useTranslations("settings.apiKeys.desktop");
  const queryClient = useQueryClient();
  const queryKey = ["desktop-sessions", userId];
  const sessions = useQuery({ queryKey, queryFn: fetchSessions }).data ?? [];
  const signOut = useMutation({
    mutationFn: async (id: string) => {
      const response = await fetch(`/api/desktop/sessions/${id}`, { method: "DELETE" });
      // 404: already signed out, in the app or in another tab.
      if (!response.ok && response.status !== 404) throw new Error(String(response.status));
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey }),
    onError: () => toast.error(t("signOutFailed")),
  });
  const shown = sessions.length > 0;
  useEffect(() => {
    // The app links to #desktop, but the browser looks for it before the list is loaded.
    if (shown && window.location.hash === "#desktop") document.getElementById("desktop")?.scrollIntoView();
  }, [shown]);
  if (!shown) return null;

  return (
    <PageSection id="desktop" titleId="desktop-title" title={t("title")} description={t("intro")}>
      <ul>
        {sessions.map((session) => (
          <li key={session.id} className="flex items-center gap-3 py-3">
            <MonitorIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{session.device === "Computer" ? t("computer") : session.device}</p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {t("meta", {
                  created: new Date(session.created_at).toLocaleDateString(),
                  used: new Date(session.last_used_at).toLocaleString(),
                })}
              </p>
            </div>
            <Button
              size="sm"
              variant="ghost"
              className="shrink-0 text-muted-foreground"
              disabled={signOut.isPending}
              onClick={() => signOut.mutate(session.id)}
            >
              <LogOutIcon className="size-3.5" />
              {t("signOut")}
            </Button>
          </li>
        ))}
      </ul>
    </PageSection>
  );
}
