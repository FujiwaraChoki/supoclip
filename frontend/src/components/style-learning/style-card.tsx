"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { EditIcon, InfoIcon, PlusIcon, PauseIcon, PlayIcon, VideoIcon } from "@/components/icons";
import { CorrectWithAi } from "@/components/style-learning/correct-with-ai";
import { BrandedPreview, LogoDialog } from "@/components/style-learning/logo-dialog";
import { changedRows, ideasFor, previewLook, type Row, type Settings } from "@/components/style-learning/settings";
import { StyleWords } from "@/components/style-learning/style-words";
import type { StyleChanges } from "@/components/style-learning/use-style-edits";
import { Button } from "@/components/ui/button";
import { MAX_PRESET_NAME } from "@/lib/clip-presets";
import { posterUrl, videoUrl, type LearnedClip, type LearnedStyle } from "@/lib/style-learning";
import { cn } from "@/lib/utils";

/** A colour may stand first. */
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const PICTURE = "relative block aspect-[9/16] w-full overflow-hidden rounded-[10px] bg-stone-900 lg:w-[180px]";

/** One of their own clips, without sound. It plays while the pointer is on it, or after a tap. */
function OwnClip({ run, clip }: { run: string; clip: LearnedClip }) {
  const t = useTranslations("styles");
  const video = useRef<HTMLVideoElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const play = () => void video.current?.play().catch(() => {});
  if (!clip.has_video) return (
    <span className={cn(PICTURE, "flex items-center justify-center text-white/60")}>
      {clip.has_poster
        // eslint-disable-next-line @next/next/no-img-element -- behind the session
        ? <img src={posterUrl(run, clip.id)} alt={clip.filename} className="size-full object-cover" /> : <VideoIcon className="size-6" />}
    </span>
  );
  return (
    <button type="button" aria-label={t(playing ? "results.pause" : "results.play", { name: clip.filename })} className={cn(PICTURE, "group/clip focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring")}
      onPointerEnter={(event) => { if (event.pointerType === "mouse") play(); }}
      onPointerLeave={(event) => { if (event.pointerType === "mouse") video.current?.pause(); }}
      // The mouse has it playing already when it clicks.
      onClick={(event) => { if (playing && (event.nativeEvent as PointerEvent).pointerType !== "mouse") video.current?.pause(); else play(); }}>
      <video ref={video} src={videoUrl(run, clip.id)} poster={clip.has_poster ? posterUrl(run, clip.id) : undefined} preload={clip.has_poster ? "none" : "metadata"} muted loop playsInline
        onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} className="size-full object-cover" />
      <span aria-hidden className={cn("absolute bottom-2 left-2 flex size-7 items-center justify-center rounded-full bg-black/60 text-white transition-opacity", playing && "opacity-0 group-focus-visible/clip:opacity-100")}>
        {playing ? <PauseIcon className="size-3.5" /> : <PlayIcon className="size-3.5" />}
      </span>
    </button>
  );
}

/** The name, changed where it stands. Leaving the field or Enter keeps it, Escape doesn't. */
function Name({ name, onRename }: { name: string; onRename: (name: string) => void }) {
  const t = useTranslations("styles");
  const [draft, setDraft] = useState<string | null>(null);
  const field = useRef<HTMLInputElement | null>(null);
  const dropped = useRef(false);
  return (
    <div className="-ml-2 -mt-1 flex min-w-0 items-center rounded-md hover:bg-muted focus-within:bg-muted focus-within:outline-2 focus-within:outline-ring">
      <input ref={field} value={draft ?? name} maxLength={MAX_PRESET_NAME} spellCheck={false} autoComplete="off" aria-label={t("results.name")}
        onFocus={(event) => { dropped.current = false; setDraft(name); event.target.select(); }}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => { const next = draft?.trim(); if (!dropped.current && next && next !== name) onRename(next); setDraft(null); }}
        onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); if (event.key === "Escape") { dropped.current = true; event.currentTarget.blur(); } }}
        className="min-w-16 max-w-full truncate bg-transparent py-1 pl-2 pr-0.5 font-display text-xl font-semibold tracking-tight outline-none [field-sizing:content]" />
      <Button type="button" variant="ghost" size="icon-sm" tabIndex={-1} aria-label={t("results.rename", { name })} onClick={() => field.current?.focus()} className="text-muted-foreground hover:bg-transparent hover:text-foreground"><EditIcon className="size-3.5" /></Button>
    </div>
  );
}

/** One style that was found: their clip beside a new video made with it, what it is in words, and the ways to change it. */
export function StyleCard({ run, style, clips, onEdit, onBusy }: {
  run: string;
  style: LearnedStyle;
  /** The clips it was learned from. */
  clips: readonly LearnedClip[];
  /** Resolves to false when the change couldn't be stored. */
  onEdit: (changes: StyleChanges) => Promise<boolean>;
  /** A correction started, or it is over (also when the card goes away). Stays the same function. */
  onBusy: (busy: boolean) => void;
}) {
  const t = useTranslations("styles");
  const [picked, setPicked] = useState<string | null>(null);
  const [undo, setUndo] = useState<Settings[]>([]);
  const [changed, setChanged] = useState<{ rows: readonly Row[]; mark: number }>({ rows: [], mark: 0 });
  const [busy, setBusy] = useState(false);
  const [branding, setBranding] = useState(false);
  useEffect(() => {
    if (!busy) return;
    onBusy(true);
    return () => onBusy(false);
  }, [busy, onBusy]);
  const { settings } = style;
  const preview = { look: previewLook(settings), whole: settings.output_format === "vertical_fit" || settings.output_format === "original", captions: settings.add_subtitles !== false };
  const clip = clips.find((item) => item.id === picked) ?? clips.find((item) => item.has_video) ?? clips[0];

  const apply = async (next: Settings, history: Settings[]) => {
    const before = undo;
    setChanged(({ mark }) => ({ rows: changedRows(settings, next), mark: mark + 1 }));
    setUndo(history);
    const stored = await onEdit({ settings: next });
    if (!stored) { setUndo(before); setChanged(({ mark }) => ({ rows: [], mark })); }
    return stored;
  };

  // Put back after being removed: the page scrolls to nothing, so say it is there again by moving in.
  return (
    <article aria-label={style.name} className="mt-4 grid animate-rise gap-6 rounded-xl bg-card p-4 shadow-surface sm:p-6 lg:grid-cols-[auto_minmax(0,1fr)] lg:gap-7">
      <div className="mx-auto flex w-full max-w-md gap-2.5 lg:mx-0 lg:w-auto lg:max-w-none">
        {clip && <figure className="min-w-0 flex-1 lg:flex-none"><OwnClip key={clip.id} run={run} clip={clip} /><figcaption className="mt-1.5 text-center text-[12.5px] text-muted-foreground">{t("results.yours")}</figcaption></figure>}
        <figure className="min-w-0 flex-1 lg:flex-none">
          <BrandedPreview {...preview} logo={style.logo} busy={busy} className={PICTURE} />
          <figcaption className="mt-1.5 text-center text-[12.5px] text-muted-foreground">{t("results.preview")}</figcaption>
        </figure>
      </div>
      <div className="flex min-w-0 flex-col">
        <div className="flex items-start justify-between gap-3">
          <Name name={style.name} onRename={(name) => void onEdit({ name })} />
          <div className="flex shrink-0 gap-1.5">
            <Button type="button" variant="secondary" size="sm" aria-label={`${t(style.logo ? "logo.change" : "logo.add")}: ${style.name}`} onClick={() => setBranding(true)}>{style.logo ? <EditIcon className="size-3.5" /> : <PlusIcon className="size-3.5" />}{t(style.logo ? "logo.change" : "logo.add")}</Button>
            <Button type="button" variant="secondary" size="sm" aria-label={t("results.removeStyle", { name: style.name })} onClick={() => void onEdit({ kept: false })}>{t("results.remove")}</Button>
          </div>
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-sm text-muted-foreground">
          <div className="flex pl-px">
            {clips.slice(0, 8).map((item) => (
              <button key={item.id} type="button" title={item.filename} aria-label={t("results.show", { name: item.filename })} aria-pressed={item.id === clip?.id} onClick={() => setPicked(item.id)}
                className={cn("-mr-1 h-9 w-[22px] overflow-hidden rounded bg-muted ring-[1.5px] ring-card transition-transform hover:-translate-y-0.5 focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none", clips.length > 1 && item.id === clip?.id && "z-[1] ring-2 ring-foreground")}>
                {item.has_poster
                  // eslint-disable-next-line @next/next/no-img-element -- behind the session
                  && <img src={posterUrl(run, item.id)} alt="" className="size-full object-cover" />}
              </button>
            ))}
          </div>
          <span>{t("results.from", { count: clips.length })}</span>
        </div>
        <div className="mt-4"><StyleWords settings={settings} changed={changed.rows} mark={changed.mark} /></div>
        <p className="mt-3 flex items-start gap-2 text-pretty text-sm text-muted-foreground">
          <InfoIcon className="mt-[3px] size-3.5 shrink-0" />{style.limits.length ? t("results.limits", { limits: style.limits.join(", ") }) : t("results.noLimits")}
        </p>
        <div className="mt-auto pt-4">
          <CorrectWithAi settings={settings} label={t("correct.label")} placeholder={t("correct.placeholder")} canUndo={undo.length > 0} onBusy={setBusy}
            ideas={ideasFor(settings).map(({ message, color, other }) => sentence(t(`ideas.${message}`, { color: color ? t(`colors.${color}`) : "", other: other ? t(`colors.${other}`) : "" })))}
            onCorrect={(next) => apply(next, [...undo, settings])}
            onUndo={() => { const before = undo.at(-1); if (before) void apply(before, undo.slice(0, -1)); }} />
        </div>
      </div>
      {branding && <LogoDialog name={style.name} logo={style.logo} preview={preview} onSave={(logo) => void onEdit({ logo })} onClose={() => setBranding(false)} />}
    </article>
  );
}

/** What is left of a style somebody took out. */
export function RemovedStyle({ name, onPutBack, focus }: { name: string; onPutBack: () => void; /** It was just removed: keep the keyboard here. */ focus: boolean }) {
  const t = useTranslations("styles");
  const button = useRef<HTMLButtonElement | null>(null);
  useEffect(() => { if (focus) button.current?.focus({ preventScroll: true }); }, [focus]);
  return (
    <div className="mt-4 flex animate-rise items-center justify-between gap-3 rounded-xl bg-muted py-3 pl-4 pr-3 text-sm text-muted-foreground sm:pl-6">
      <span className="min-w-0 [overflow-wrap:anywhere]">{t("results.removed", { name })}</span>
      <Button ref={button} type="button" variant="ghost" size="sm" className="text-foreground" onClick={onPutBack}>{t("results.putBack")}</Button>
    </div>
  );
}
