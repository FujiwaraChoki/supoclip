"use client";

import Link from "next/link";
import { useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { ChevronDown, Copy, Download, Expand, FileText, Film, Loader2, Play, Scissors, Sparkles } from "lucide-react";

import { FeedbackButton } from "@/components/feedback-button";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EXPORT_PRESETS, getClipUrl } from "@/lib/clip-actions";
import { useCopyText } from "@/lib/copy-text";
import { formatClipDuration } from "@/lib/generations";
import { clipTitle, draftAction, EditStatus, ViralityScore, whyPicked, type WallClip } from "./clip-wall";

function ResultPlayer({ clip, title, onOpen, rendering }: {
  clip: WallClip;
  title: string;
  onOpen: () => void;
  rendering: boolean;
}) {
  const t = useTranslations("task");
  const video = useRef<HTMLVideoElement>(null);
  const [ratio, setRatio] = useState(9 / 16);
  const [started, setStarted] = useState(false);
  const [failed, setFailed] = useState(false);
  const [posterFailed, setPosterFailed] = useState(false);
  const poster = !posterFailed && clip.thumbnail_url ? getClipUrl(clip.thumbnail_url) : undefined;
  return (
    <div
      className="relative max-w-full shrink-0 self-center overflow-hidden rounded-2xl bg-zinc-950 text-white shadow-lg ring-1 ring-black/10 [--height:clamp(12rem,calc(100svh-25rem),45svh)] md:max-w-[50%] md:self-start md:[--height:min(70svh,42rem)]"
      style={{ aspectRatio: ratio, width: `calc(var(--height) * ${ratio})` }}
    >
      {started ? (
        <video
          ref={video}
          src={getClipUrl(clip.video_url, clip.media_version ?? clip.filename)}
          poster={poster}
          className="absolute inset-0 size-full object-contain"
          aria-label={title}
          controls playsInline autoPlay
          onLoadedData={({ currentTarget }) => {
            if (document.activeElement === document.body) currentTarget.focus({ preventScroll: true });
          }}
          onLoadedMetadata={({ currentTarget }) => {
            if (currentTarget.videoHeight) setRatio(currentTarget.videoWidth / currentTarget.videoHeight);
          }}
          onError={() => { setStarted(false); setFailed(true); }}
        />
      ) : (
        <>
          {poster && (
            // eslint-disable-next-line @next/next/no-img-element -- session-authenticated thumbnail
            <img src={poster} alt="" className="absolute inset-0 size-full object-contain"
              onError={() => setPosterFailed(true)}
              onLoad={({ currentTarget }) => {
                if (currentTarget.naturalHeight) setRatio(currentTarget.naturalWidth / currentTarget.naturalHeight);
              }} />
          )}
          {failed ? (
            <div role="alert" className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/80 p-3 text-center text-sm">
              {t("clipLoadFailed")}
              <Button variant="secondary" onClick={() => { setFailed(false); setStarted(true); }}>{t("retryPlayback")}</Button>
            </div>
          ) : (
            <button type="button" disabled={rendering} onClick={() => setStarted(true)} aria-label={t("playClip", { title })}
              className="group absolute inset-0 grid place-items-center focus-visible:outline-2 focus-visible:-outline-offset-4">
              <span className="grid size-14 place-items-center rounded-full bg-white/95 text-black shadow-lg transition-transform motion-safe:group-hover:scale-105">
                <Play className="ml-1 size-6 fill-current" />
              </span>
              <span className="absolute bottom-3 left-3 rounded-md bg-black/60 px-2 py-1 text-xs font-medium tabular-nums backdrop-blur-sm">{formatClipDuration(clip.duration)}</span>
            </button>
          )}
        </>
      )}
      <button type="button" disabled={rendering} aria-label={t("preview", { title })} title={t("preview", { title })}
        onClick={() => { video.current?.pause(); onOpen(); }}
        className="absolute right-2 top-2 grid size-9 place-items-center rounded-full bg-black/50 backdrop-blur-sm hover:bg-black/75 focus-visible:outline-2">
        <Expand className="size-4" />
      </button>
      {rendering && (
        <div role="status" className="pointer-events-none absolute inset-0 flex items-center justify-center gap-2 bg-black/65 text-sm">
          <Loader2 className="size-4 animate-spin" />{t("fx.rendering")}
        </div>
      )}
    </div>
  );
}

export function SingleClipResult({ clip, hookLabel, taskId, rendering, busy, editable, onOpen, onDownload, publish }: {
  clip: WallClip;
  hookLabel?: string;
  taskId: string;
  rendering: boolean;
  busy: boolean;
  editable: boolean;
  onOpen: () => void;
  onDownload: (preset: string) => void;
  publish: ReactNode;
}) {
  const t = useTranslations("task");
  const title = clipTitle(clip, t);
  const why = whyPicked(clip);
  const copyText = useCopyText();
  const transcript = useRef<HTMLParagraphElement>(null);
  return (
    <article data-single-result data-tour="task-clips" aria-busy={rendering} className="flex min-w-0 flex-col gap-5 md:flex-row md:gap-10 lg:gap-14">
      <ResultPlayer key={rendering ? "rendering" : clip.media_version ?? clip.filename} clip={clip} title={title} rendering={rendering} onOpen={onOpen} />
      <div className="min-w-0 flex-1 md:pt-4">
        <h2 className="font-display text-xl font-bold leading-tight tracking-tight break-words sm:text-2xl lg:text-3xl">{title}</h2>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm tabular-nums text-muted-foreground">
          <ViralityScore clip={clip} hookLabel={hookLabel} />
          {clip.start_time && (
            <span title={t("sourceMoment", { time: clip.start_time })}>
              <span className="max-sm:sr-only">{t("sourceMoment", { time: clip.start_time })}</span>
              <span aria-hidden className="flex items-center gap-1 text-xs sm:hidden"><Film className="size-3.5" />{clip.start_time}</span>
            </span>
          )}
          {editable && <EditStatus clip={clip} />}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2 md:mt-5">
          {editable && !rendering && (
            <Button size="lg" asChild className="max-md:flex-1 max-sm:has-[>svg]:px-3">
              <Link href={`/tasks/${taskId}/edit?clip=${clip.id}`}><Scissors />{t(draftAction(clip) ?? "edit")}</Link>
            </Button>
          )}
          <div className="inline-flex max-md:flex-1">
            <Button variant="outline" size="lg" className="flex-1 rounded-r-none focus-visible:z-10 max-sm:has-[>svg]:px-3"
              disabled={busy || rendering} onClick={() => onDownload("original")} aria-label={t("downloadNamed", { title })}>
              {busy ? <Loader2 className="animate-spin" /> : <Download />}{t("download")}
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon-lg" disabled={busy || rendering} className="rounded-l-none border-l-0"
                  aria-label={t("downloadFormat")} title={t("downloadFormat")}><ChevronDown /></Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <div className="px-2 py-1.5 text-xs text-muted-foreground">{t("downloadAs")}</div>
                <DropdownMenuItem onSelect={() => onDownload("original")}>{t("original")}</DropdownMenuItem>
                <DropdownMenuSeparator />
                {EXPORT_PRESETS.map(({ id, label }) => (
                  <DropdownMenuItem key={id} onSelect={() => onDownload(id)}>{label}</DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          {publish}
        </div>
        {clip.text && (
          <section className="mt-6 border-t pt-4 md:mt-8">
            <div className="flex items-center gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold"><FileText className="size-4" />{t("transcript.heading")}</h3>
              <Button variant="ghost" size="icon" className="text-muted-foreground" aria-label={t("copyTranscript")} title={t("copyTranscript")}
                onClick={() => void copyText(clip.text, transcript.current)}><Copy /></Button>
            </div>
            <p ref={transcript} className="mt-2 max-h-64 overflow-y-auto text-[15px] leading-7 break-words whitespace-pre-wrap text-foreground/80">{clip.text}</p>
          </section>
        )}
        {why && (
          <details className="group mt-6 border-t">
            <summary className="flex cursor-pointer list-none items-center gap-2 py-4 text-sm font-medium text-muted-foreground hover:text-foreground [&::-webkit-details-marker]:hidden">
              <Sparkles className="size-4" />{t("review.why")}<ChevronDown className="ml-auto size-4 group-open:rotate-180" />
            </summary>
            <p className="pb-4 text-sm leading-relaxed break-words text-muted-foreground">{why}</p>
          </details>
        )}
        <FeedbackButton inline />
      </div>
    </article>
  );
}
