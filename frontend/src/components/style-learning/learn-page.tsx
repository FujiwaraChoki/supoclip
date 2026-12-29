"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { PAGE } from "@/components/app/page";
import { PageError } from "@/components/app/page-state";
import { AddClips } from "@/components/style-learning/add-clips";
import { forgetKey } from "@/components/style-learning/learn-key";
import { LearningScreen } from "@/components/style-learning/learning-screen";
import { Results } from "@/components/style-learning/results";
import { movedOn } from "@/components/style-learning/use-style-edits";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useLearning } from "@/hooks/use-learning";
import { ApiRequestError } from "@/lib/api-error";
import { useSession } from "@/lib/auth-client";
import { signInPath } from "@/lib/auth-redirect";
import { presetKeys, type ClipPreset } from "@/lib/clip-presets";
import { discardRun, learningKeys, openRun, startLearning, type LearningAccess, type LearningRun } from "@/lib/style-learning";

const OPEN = ["adding", "learning", "ready", "failed"];

function Waiting() {
  const t = useTranslations("styles");
  return (
    <main className={PAGE}>
      <p role="status" className="sr-only">{t("loading")}</p>
      <Skeleton className="h-10 w-72 max-w-full" />
      <div className="mt-8 grid gap-4 md:grid-cols-2"><Skeleton className="h-88 rounded-xl" /><Skeleton className="h-88 rounded-xl" /></div>
    </main>
  );
}

/** A run that couldn't be learned from: why, and the way on that helps. */
function Failed({ run, onRetry, onStartOver }: { run: LearningRun; onRetry: () => Promise<void>; onStartOver: () => Promise<void> }) {
  const t = useTranslations("styles");
  const [busy, setBusy] = useState(false);
  const why = run.error_code ?? "internal";
  // The same clips again won't look any different.
  const needsClips = why === "no_styles" || why === "clips_unreadable";
  const act = (work: () => Promise<void>) => async () => { setBusy(true); await work(); setBusy(false); };
  return (
    <main className="m-auto w-full max-w-md px-4 py-16 text-center">
      <h1 className="text-balance font-display text-2xl font-semibold tracking-tight">{t(`failed.${why}.title`)}</h1>
      <p className="mt-2 text-pretty text-sm leading-relaxed text-muted-foreground">{t(`failed.${why}.body`)}</p>
      <div className="mt-6 flex flex-wrap justify-center gap-2">
        <Button type="button" variant={needsClips ? "secondary" : "default"} disabled={busy} className={needsClips ? "order-2" : undefined} onClick={act(onRetry)}>{t("failed.retry")}</Button>
        <Button type="button" variant={needsClips ? "default" : "secondary"} disabled={busy} onClick={act(onStartOver)}>{t("failed.startOver")}</Button>
      </div>
      <p className="mt-3 text-xs text-muted-foreground">{t("failed.startOverHint")}</p>
    </main>
  );
}

/** `/learn`: the run somebody has going, at the step it is at. The status decides, so any tab or device shows the same. */
export function LearnPage() {
  const t = useTranslations("styles");
  const locale = useLocale();
  const router = useRouter();
  const client = useQueryClient();
  const { data: session, isPending } = useSession();
  const user = session?.user?.id;
  const { enabled, run, loading, unreachable } = useLearning();
  const [failed, setFailed] = useState(false);
  /** The run whose learning was on this screen, until its ending has been seen. */
  const [watched, setWatched] = useState<string | null>(null);
  /** A run was on this page. When it is over, so is the page: only a new visit starts another. */
  const seen = useRef(false);
  /** The run that was just finished: it stays on screen until Create is there. */
  const [finished, setFinished] = useState<LearningRun | null>(null);
  const opening = useRef(false);

  const open = finished ?? (run && OPEN.includes(run.status) ? run : null);
  if (open?.status === "learning" && watched !== open.id) setWatched(open.id);

  const setRun = useCallback((change: (run: LearningRun) => LearningRun) =>
    client.setQueryData<LearningAccess>(learningKeys.of(user), (old) => (old?.run ? { ...old, run: change(old.run) } : old)), [client, user]);
  const begin = useCallback(async () => {
    if (opening.current) return;
    opening.current = true;
    setFailed(false);
    try {
      const { run: made, after } = await openRun(locale);
      // An answer to a question asked before must not take the new run away again.
      await client.cancelQueries({ queryKey: learningKeys.of(user) });
      client.setQueryData<LearningAccess>(learningKeys.of(user), { enabled: true, run: made, after });
    } catch {
      setFailed(true);
    } finally {
      opening.current = false;
    }
  }, [client, locale, user]);

  useEffect(() => {
    if (isPending || finished) return;
    if (!user) { router.replace(signInPath("/learn")); return; }
    if (loading || unreachable) return;
    if (!enabled) { router.replace("/"); return; }
    if (open) { seen.current = true; return; }
    if (seen.current) router.replace("/");
    else if (!failed) void begin();
  }, [isPending, user, loading, unreachable, enabled, open, finished, failed, begin, router]);

  const refresh = useCallback(() => void client.invalidateQueries({ queryKey: learningKeys.of(user) }), [client, user]);

  /** The run is over: nothing of it stays behind. */
  const forget = (done: LearningRun) => {
    forgetKey(done.id);
    client.setQueryData<LearningAccess>(learningKeys.of(user), (old) => (old ? { ...old, run: null } : old));
  };
  const close = (done: LearningRun) => { setFinished(done); forget(done); };
  const saved = (done: LearningRun) => (presets: ClipPreset[]) => {
    close(done);
    client.setQueryData<ClipPreset[]>(presetKeys.all, (old = []) => [...old.filter((item) => !presets.some((made) => made.id === item.id)), ...presets].sort((a, b) => a.name.localeCompare(b.name)));
    void client.invalidateQueries({ queryKey: presetKeys.all });
    toast.success(t("results.saved", { count: presets.length }), { description: presets.map((preset) => preset.name).join(", ") });
    // The confetti starts at the button, so the button stays for a moment.
    setTimeout(() => router.push("/?presets=open"), 600);
  };
  const discard = async (id: string) => {
    try {
      await discardRun(id);
      return true;
    } catch (error) {
      if (movedOn(error)) return true;
      toast.error(t("discardFailed"));
      return false;
    }
  };

  if (unreachable) return <PageError message={t("openFailed")} retry={refresh} />;
  if (failed && !open) return <PageError message={t("openFailed")} retry={() => void begin()} />;
  if (!open || !enabled) return <Waiting />;
  if (open.status === "adding") return <AddClips key={open.id} run={open} onChange={setRun} onGone={refresh} />;
  // One element from the first look to the finale, so it goes from one to the other without a break.
  if (open.status === "learning" || (open.status === "ready" && watched === open.id)) {
    return <LearningScreen key={open.id} run={open} onDone={() => { setWatched(null); window.scrollTo?.(0, 0); }} onLeave={() => router.push("/")} />;
  }
  if (open.status === "failed") {
    return (
      <Failed run={open}
        onRetry={async () => {
          try { const { run: started } = await startLearning(open.id); setRun(() => started); } catch (error) {
            toast.error(t(error instanceof ApiRequestError && error.code === "DAILY_LIMIT" ? "start.limit" : "start.failed"));
            if (movedOn(error)) refresh();
          }
        }}
        // Without a run this page opens a new one, and says so when that doesn't work.
        onStartOver={async () => { if (await discard(open.id)) { seen.current = false; forget(open); } }} />
    );
  }
  return (
    <Results key={open.id} run={open} onChange={setRun} onSaved={saved(open)}
      onGone={refresh}
      onDiscard={async () => { if (await discard(open.id)) { close(open); router.push("/"); } }} />
  );
}
