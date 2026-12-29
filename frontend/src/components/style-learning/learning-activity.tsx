"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useLearning, useLiveLearning } from "@/hooks/use-learning";
import { activitySource } from "@/lib/activities";

const HREF = "/learn";
/** How long after its last clip an agent still counts as adding: it may stop without saying so. */
const AGENT_QUIET_MS = 90_000;

/** Learning in the sidebar, live on every page. The only place where the two meet. */
export function LearningActivity() {
  const t = useTranslations("learning.activity");
  const { run } = useLearning();
  useLiveLearning();
  const source = useRef<ReturnType<typeof activitySource> | null>(null);

  const status = run?.status;
  const total = run?.clips.length ?? 0;
  const learned = run?.clips.filter((clip) => clip.status === "learned" || clip.status === "failed").length ?? 0;
  const styles = run?.styles.length ?? 0;
  const byAgent = run?.clips.filter((clip) => clip.added_by === "agent").length ?? 0;
  const [quietAt, setQuietAt] = useState(0);
  const agentAdds = status === "adding" && byAgent > 0 && !run?.agent_done && quietAt !== byAgent;
  useEffect(() => {
    if (!agentAdds) return;
    const timer = setTimeout(() => setQuietAt(byAgent), AGENT_QUIET_MS);
    return () => clearTimeout(timer);
  }, [agentAdds, byAgent]);

  // One source for as long as the shell is there, updated in place, so its card never blinks.
  useEffect(() => {
    source.current = activitySource();
    return () => source.current?.stop();
  }, []);
  useEffect(() => {
    const put = (title: string, detail: string, progress: number | null, state: "running" | "ready" | "failed" = "running") =>
      source.current?.put({ id: "learning", title, detail, progress, state, href: HREF });
    if (status === "adding" && total > 0) {
      if (agentAdds) put(t("adding.title"), t("adding.byAgent", { count: total }), null);
      else put(t("adding.title"), t("adding.clips", { count: total }), 0);
    } else if (status === "learning") {
      // Comparing the clips comes after the last one, so it never looks finished before it is.
      put(t("learning.title"), learned < total ? t("learning.clips", { learned, total }) : t("learning.almost"), (learned + 0.3) / (total + 1));
    } else if (status === "ready") put(t("ready.title", { count: styles }), t("ready.detail"), 1, "ready");
    else if (status === "failed") put(t("failed.title"), t("failed.detail"), 0, "failed");
    else source.current?.remove("learning");
  }, [t, status, total, learned, styles, agentAdds]);
  return null;
}
