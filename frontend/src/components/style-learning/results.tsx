"use client";

import { useCallback, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";

import { PAGE, PAGE_TITLE } from "@/components/app/page";
import { LoadingIcon } from "@/components/icons";
import { PageFoot } from "@/components/style-learning/page-foot";
import { RemovedStyle, StyleCard } from "@/components/style-learning/style-card";
import { movedOn, useStyleEdits } from "@/components/style-learning/use-style-edits";
import { Button } from "@/components/ui/button";
import { ApiRequestError } from "@/lib/api-error";
import type { ClipPreset } from "@/lib/clip-presets";
import { celebrate } from "@/lib/confetti";
import { MIN_CLIPS, posterUrl, saveStyles, type LearnedClip, type LearningRun } from "@/lib/style-learning";
import { cn } from "@/lib/utils";

/** Clips that ended up in no style, with why. */
function LeftOver({ run, clips, title, body }: { run: string; clips: readonly LearnedClip[]; title: string; body: string }) {
  if (!clips.length) return null;
  return (
    <div className="mt-5 flex items-center gap-3.5 text-sm text-muted-foreground">
      <div className="flex shrink-0 pr-1">
        {clips.slice(0, 4).map((clip) => (
          <span key={clip.id} title={clip.filename} className="-mr-2 h-16 w-9 overflow-hidden rounded-[5px] bg-muted ring-2 ring-canvas last:mr-0">
            {clip.has_poster
              // eslint-disable-next-line @next/next/no-img-element -- behind the session
              && <img src={posterUrl(run, clip.id)} alt={clip.filename} className="size-full object-cover" />}
          </span>
        ))}
      </div>
      <p className="text-pretty"><b className="font-semibold text-foreground">{title}</b><br />{body}</p>
    </div>
  );
}

/** What was learned, to look over before it becomes presets. Every change is stored as it is made. */
export function Results({ run, onChange, onSaved, onDiscard, onGone }: {
  run: LearningRun;
  onChange: (change: (run: LearningRun) => LearningRun) => void;
  onSaved: (presets: ClipPreset[]) => void;
  onDiscard: () => Promise<void>;
  /** The run was finished somewhere else: ask what it is now. */
  onGone: () => void;
}) {
  const t = useTranslations("styles");
  const onFailed = useCallback((error: unknown) => {
    toast.error(t("results.editFailed"));
    if (movedOn(error)) onGone();
  }, [t, onGone]);
  const { edit, settled } = useStyleEdits(run, onChange, onFailed);
  const [saving, setSaving] = useState(false);
  /** How many styles Claude is changing. Saving now would leave those changes out. */
  const [correcting, setCorrecting] = useState(0);
  const onBusy = useCallback((busy: boolean) => setCorrecting((count) => count + (busy ? 1 : -1)), []);
  const [removed, setRemoved] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement | null>(null);

  const styles = [...run.styles].sort((a, b) => a.position - b.position);
  const kept = styles.filter((style) => style.kept).length;
  const unread = run.clips.filter((clip) => clip.status === "failed");
  const odd = run.clips.filter((clip) => clip.style_id === null && clip.status !== "failed");

  const save = async () => {
    setSaving(true);
    // A change that is still on its way, or that has just been put back, isn't what they are looking at.
    if (!(await settled())) { setSaving(false); return; }
    try {
      const { presets } = await saveStyles(run.id);
      const box = button.current?.getBoundingClientRect();
      celebrate(box ? { x: box.left + box.width / 2, y: box.top + box.height / 2 } : undefined, "dots");
      onSaved(presets);
    } catch (error) {
      toast.error(t(error instanceof ApiRequestError && error.code === "LIMIT_REACHED" ? "results.limit" : "results.saveFailed"));
      setSaving(false);
      if (movedOn(error)) onGone();
    }
  };

  return (
    <main className="flex flex-1 flex-col">
      <div className={cn(PAGE, "pb-12")}>
        <h1 className={cn(PAGE_TITLE, "text-balance")}>{t("results.title", { count: styles.length })}</h1>
        <p className="mt-1.5 max-w-[62ch] text-pretty text-sm leading-relaxed text-muted-foreground">{t("results.body")}</p>
        <div className="mt-6">
          {styles.map((style) => style.kept ? (
            <StyleCard key={style.id} run={run.id} style={style} clips={run.clips.filter((clip) => clip.style_id === style.id)} onBusy={onBusy}
              onEdit={(changes) => { if (changes.kept === false) setRemoved(style.id); return edit(style.id, changes); }} />
          ) : (
            <RemovedStyle key={style.id} name={style.name} focus={removed === style.id} onPutBack={() => { setRemoved(null); void edit(style.id, { kept: true }); }} />
          ))}
        </div>
        <LeftOver run={run.id} clips={odd} title={t("results.odd", { count: odd.length })} body={t("results.oddBody", { count: MIN_CLIPS })} />
        <LeftOver run={run.id} clips={unread} title={t("results.unread", { count: unread.length })} body={t("results.unreadBody")} />
      </div>
      <PageFoot hint={kept ? t("results.cleanup") : t("results.nothingKept")}>
        {kept > 0
          ? <Button ref={button} type="button" disabled={saving || correcting > 0} onClick={() => void save()}>{saving && <LoadingIcon className="animate-spin" />}{t("results.save", { count: kept })}</Button>
          : <Button type="button" variant="secondary" disabled={saving} onClick={async () => { setSaving(true); await onDiscard(); setSaving(false); }}>{t("results.discard")}</Button>}
      </PageFoot>
    </main>
  );
}
