"use client";

import { useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { ChevronDown, Expand, Loader2, Play } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ClipActions } from "./clip-download";
import { ClipTranscript } from "./clip-transcript";
import { getClipUrl } from "@/lib/clip-actions";
import { formatClipDuration } from "@/lib/generations";
import { clipTitle, EditStatus, ViralityScore, whyPicked, type WallClip } from "./clip-wall";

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
      className="relative max-w-full shrink-0 self-center overflow-hidden rounded-2xl bg-zinc-950 text-white shadow-lg ring-1 ring-black/10 [--height:clamp(13rem,calc(100svh-24rem),52svh)] md:max-w-[50%] md:self-start md:[--height:min(70svh,42rem)]"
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

export function SingleClipResult({ clip, hookLabel, taskId, rendering, busy, editable, onOpen, onDownload, onShare, sharing, publish }: {
  clip: WallClip;
  hookLabel?: string;
  taskId: string;
  rendering: boolean;
  busy: boolean;
  editable: boolean;
  onOpen: () => void;
  onDownload: (preset: string) => void;
  onShare?: () => void;
  sharing?: boolean;
  publish: ReactNode;
}) {
  const t = useTranslations("task");
  const title = clipTitle(clip, t);
  const why = whyPicked(clip);
  return (
    <article data-tour="task-clips" aria-busy={rendering} className="flex min-w-0 flex-col gap-5 md:flex-row md:gap-10 lg:gap-14">
      <ResultPlayer key={rendering ? "rendering" : clip.media_version ?? clip.filename} clip={clip} title={title} rendering={rendering} onOpen={onOpen} />
      <div className="min-w-0 flex-1 space-y-4 md:pt-4">
        <div>
          <h2 className="font-display text-xl font-bold leading-tight tracking-tight break-words sm:text-2xl lg:text-3xl">{title}</h2>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm tabular-nums text-muted-foreground">
            <ViralityScore clip={clip} hookLabel={hookLabel} />
            {clip.start_time && <span className="max-sm:text-xs">{t("sourceMoment", { time: clip.start_time })}</span>}
            {editable && <EditStatus clip={clip} />}
          </div>
        </div>
        <ClipActions clip={clip} taskId={taskId} title={title} editable={editable && !rendering} busy={busy || rendering}
          onDownload={onDownload} onShare={onShare} shareLabel={t("copyShare")} sharing={sharing}>
          {publish}
        </ClipActions>
        {clip.text && <ClipTranscript text={clip.text} />}
        {why && (
          <details className="group border-t">
            <summary className="flex cursor-pointer list-none items-center gap-2 py-3 text-sm font-semibold [&::-webkit-details-marker]:hidden">
              {t("review.why")}<ChevronDown className="size-4 text-muted-foreground group-open:rotate-180" />
            </summary>
            <p className="pb-4 text-sm leading-relaxed break-words text-muted-foreground">{why}</p>
          </details>
        )}
      </div>
    </article>
  );
}
