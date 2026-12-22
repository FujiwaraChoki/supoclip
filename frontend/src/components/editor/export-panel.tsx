"use client";
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  AlertCircle,
  Cloud,
  Download,
  Loader2,
  Monitor,
  X,
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  finalDuration,
  mappedFx,
  outputSize,
  timecode,
  type EditDocument,
  type EditorState,
  type ExportJob,
} from "@/lib/editor/document";
import { useSession } from "@/lib/auth-client";
import { trackClipExport } from "@/lib/clip-export-tracking";
import { exportDraft } from "@/lib/editor/export-draft";
import {
  BROWSER_EXPORT_REFUSAL_MESSAGES,
  browserExportRefusal,
  type BrowserExportRefusal,
} from "@/lib/fx/offline-mix";
import { singleFlight } from "@/lib/editor/single-flight";
import { editorRequest } from "./use-editor";
import { editorMessage } from "./studio-ui";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import type { ScoredClip } from "@/components/app/clip-wall";
import type { WorkflowMeta } from "@/lib/workflows";
export interface ClipSummary extends ScoredClip {
  id: string;
  filename: string;
  clip_order: number;
  duration: number;
  text: string;
  video_url: string;
  hook_title?: string | null;
  /** Series parts only. */
  part_number?: number | null;
  workflow_role?: string | null;
  workflow_meta?: WorkflowMeta;
  /** True when the clip has editor draft edits that haven't been saved back to the clip yet. */
  has_unapplied_edits?: boolean;
}
/** The draft adds sound of its own (sound effects, bleeps or music) on top of the voice. */
export function hasEditAudio(doc: EditDocument): boolean {
  if (!doc.fx) return false;
  return !!doc.fx.music || mappedFx(doc).some((cue) => cue.kind === "sfx" || cue.kind === "bleep");
}

interface Job extends ExportJob {
  endpoint: string;
  clipOrder: number;
}
interface Props {
  open: boolean;
  setOpen: (open: boolean) => void;
  taskId: string;
  clip: ClipSummary;
  doc: EditDocument;
  asset: EditorState;
  save: () => Promise<void>;
}

function abortableSleep(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.reject(signal.reason ?? new DOMException("Aborted", "AbortError"));
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal?.reason ?? new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export async function readyEditor(
  endpoint: string,
  signal?: AbortSignal,
): Promise<EditorState> {
  let state = await editorRequest<EditorState>(endpoint, "GET", undefined, signal);
  if (state.status === "unprepared" || state.status === "failed")
    await editorRequest(`${endpoint}/prepare`, "POST", undefined, signal);
  const started = Date.now();
  while (state.status !== "ready") {
    signal?.throwIfAborted();
    if (Date.now() - started > 600_000)
      throw new Error(
        "Source preparation is taking longer than expected. Reopen the editor to check its status.",
      );
    await abortableSleep(1500, signal);
    state = await editorRequest<EditorState>(endpoint, "GET", undefined, signal);
    if (state.status === "failed")
      throw new Error(state.error || "Could not prepare clip");
  }
  return state;
}
export const ExportPanel = memo(function ExportPanel({
  open,
  setOpen,
  taskId,
  clip,
  doc,
  asset,
  save,
}: Props) {
  const t = useTranslations("editor");
  const userId = useSession().data?.user?.id;
  const [preset, setPreset] = useState("tiktok"),
    [mode, setMode] = useState("server"),
    [progress, setProgress] = useState<number | null>(null),
    [busy, setBusy] = useState(false);
  const [browserSupport, setBrowserSupport] = useState<{
    supported: boolean;
    kind: "background" | "mp4" | "opus";
  } | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]),
    [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const endpoint = `/api/tasks/${taskId}/clips/${clip.id}/editor`;
  const size = outputSize(doc, asset.width, asset.height),
    // Speed ramps and freeze frames change the length: show the finished clip's.
    duration = open || busy ? finalDuration(doc) : 0;
  const wantsAudio = open || busy ? asset.hasAudio || hasEditAudio(doc) : asset.hasAudio;
  // Dynamic edits only the server renders (speed ramps, freezes, reactions, text behind the speaker).
  const refusal = open || busy ? browserExportRefusal(doc) : null;
  const refusalText = (reason: BrowserExportRefusal) => t(`export.refusal.${reason}`);
  // A draft that only the server can render never stays on browser export.
  useEffect(() => {
    if (refusal && mode === "browser" && !busy) setMode("server");
  }, [refusal, mode, busy]);
  useEffect(() => {
    if (!open) return;
    let stopped = false;
    setBrowserSupport(null);
    void import("mediabunny")
      .then(async (m) => {
        const video = await m.canEncodeVideo("avc", {
          width: size.width,
          height: size.height,
          bitrate: preset === "reels" ? 12_000_000 : 10_000_000,
        });
        const aac = !wantsAudio || (await m.canEncodeAudio("aac"));
        const audio = aac || (await m.canEncodeAudio("opus"));
        if (!stopped)
          setBrowserSupport({
            supported: video && audio,
            kind: !video || !audio ? "background" : aac ? "mp4" : "opus",
          });
      })
      .catch(() => {
        if (!stopped)
          setBrowserSupport({
            supported: false,
            kind: "background",
          });
      });
    return () => {
      stopped = true;
    };
  }, [open, size.width, size.height, preset, wantsAudio]);
  // Inspect just this clip. Opening Export must never prepare another source.
  const [flight] = useState(singleFlight);
  const load = useCallback(async (signal: AbortSignal) => {
    try {
      const state = await editorRequest<EditorState>(endpoint, "GET", undefined, signal);
      if (!signal.aborted) setJobs((state.jobs || []).map(job => ({
        ...job, endpoint, clipOrder: clip.clip_order,
      })));
    } catch {
      if (!signal.aborted) setError(t("errors.load"));
    }
  }, [endpoint, clip.clip_order, t]);
  const refresh = useCallback(() => flight(load), [flight, load]);
  useEffect(() => {
    if (!open) return;
    void refresh();
    const timer = setInterval(
      () => void flight(load, { skipIfBusy: true }),
      3000,
    );
    return () => {
      clearInterval(timer);
      flight.reset();
    };
  }, [open, refresh, flight, load]);
  // Also covers a refresh started while the panel was closed.
  useEffect(() => () => flight.reset(), [flight]);
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (!busy || mode !== "browser") return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [busy, mode]);
  const start = async () => {
    setBusy(true);
    setError(null);
    const control = new AbortController();
    controller.current = control;
    try {
      await save();
      if (mode === "browser") {
        setProgress(0);
        await exportDraft(
          `${endpoint}/media/clean.mp4`,
          doc,
          asset,
          preset,
          control.signal,
          setProgress,
        );
        if (userId) void trackClipExport({ userId, surface: "editor", format: preset });
        toast.success(t("export.exported"));
      } else {
        control.signal.throwIfAborted();
        await editorRequest(`${endpoint}/exports`, "POST", {
          basis: asset.basis, preset, document: doc,
        }, control.signal);
        await refresh();
        toast.success(t("export.backgroundStarted"));
      }
    } catch (e) {
      if (!control.signal.aborted) {
        const reason = (Object.keys(BROWSER_EXPORT_REFUSAL_MESSAGES) as BrowserExportRefusal[])
          .find((key) => e instanceof Error && e.message === BROWSER_EXPORT_REFUSAL_MESSAGES[key]);
        setError(reason ? refusalText(reason) : e instanceof Error ? editorMessage(t, e.message) : t("errors.exportFailed"));
      }
      else toast.info(t("export.cancelled"));
    } finally {
      setBusy(false);
      setProgress(null);
      controller.current = null;
    }
  };
  const voice = !asset.hasAudio
    ? null
    : doc.muted
      ? t("export.muted")
      : t("export.volume", { volume: Math.round(doc.volume * 100) });
  const editAudio = hasEditAudio(doc) ? t("export.editAudio") : null;
  const audioSummary = voice && editAudio ? `${voice} · ${editAudio}` : voice ?? editAudio ?? t("export.noAudio");
  const summary = [
    [t("export.resolution"), `${size.width} × ${size.height}`],
    [t("export.duration"), timecode(duration)],
    [t("export.audio"), audioSummary],
    [
      t("export.estimatedSize"),
      t("export.sizeValue", {
        size: (((preset === "reels" ? 12 : 10) * duration) / 8).toFixed(1),
      }),
    ],
  ];
  const modes = [
    {
      id: "server",
      Icon: Cloud,
      title: t("export.background"),
      detail: t("export.backgroundDetail"),
      disabled: busy,
    },
    {
      id: "browser",
      Icon: Monitor,
      title: t("export.onDevice"),
      detail: refusal
        ? refusalText(refusal)
        : browserSupport
          ? t(`export.browser.${browserSupport.kind}`)
          : t("export.checking"),
      disabled: busy || !!refusal || !browserSupport?.supported,
    },
  ];
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && setOpen(next)}>
      <DialogContent className="max-h-[90vh] gap-5 overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="font-display text-2xl">
            {t("export.title")}
          </DialogTitle>
          <DialogDescription>
            {t("export.description")}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">{t("export.platform")}</p>
          <ToggleGroup
            type="single"
            variant="outline"
            aria-label={t("export.preset")}
            className="w-full"
            value={preset}
            disabled={busy}
            onValueChange={(value) => value && setPreset(value)}
          >
            {[
              ["tiktok", "TikTok"],
              ["reels", "Reels"],
              ["shorts", "Shorts"],
            ].map(([id, label]) => (
              <ToggleGroupItem key={id} value={id} className="flex-1">
                {label}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-lg border bg-muted/40 p-4 text-sm">
          {summary.map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="font-medium tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">{t("export.renderOn")}</p>
          <div className="grid grid-cols-2 gap-2">
            {modes.map(({ id, Icon, title, detail, disabled }) => (
              <button
                key={id}
                disabled={disabled}
                aria-pressed={mode === id}
                className={cn(
                  "rounded-lg border p-3 text-left transition-colors outline-none hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50",
                  mode === id && "border-primary ring-1 ring-primary",
                )}
                onClick={() => setMode(id)}
              >
                <Icon className="mb-2 size-4" />
                <span className="block text-sm font-medium">{title}</span>
                <span className="block text-xs text-muted-foreground">
                  {detail}
                </span>
              </button>
            ))}
          </div>
          {mode === "browser" && browserSupport?.kind === "opus" && (
            <p className="text-xs text-muted-foreground">
              {t("export.opusNote")}
            </p>
          )}
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertCircle />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {busy ? (
          <div className="space-y-2 rounded-lg border p-3">
            <div className="flex items-center justify-between text-sm">
              <span className="flex items-center gap-2">
                <Loader2 className="size-4 animate-spin" />
                {progress !== null
                  ? t("export.exporting", { progress })
                  : t("export.savingDraft")}
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => controller.current?.abort()}
              >
                {t("export.cancel")}
              </Button>
            </div>
            {progress !== null && (
              <Progress aria-label={t("export.browserProgress")} value={progress} />
            )}
          </div>
        ) : (
          <div className="flex flex-col-reverse gap-2 sm:flex-row">
            <Button
              disabled={mode === "browser" && (!!refusal || !browserSupport?.supported)}
              onClick={() => void start()}
              className="sm:flex-1"
            >
              <Download />
              {t("export.exportClip")}
            </Button>
          </div>
        )}
        {jobs.length > 0 && (
          <div className="space-y-2 border-t pt-4">
            <h3 className="text-sm font-semibold">{t("export.queue")}</h3>
            <ul className="divide-y rounded-lg border">
              {jobs.map((job) => (
                <li
                  key={`${job.endpoint}/${job.id}`}
                  className="flex items-center gap-3 p-3 text-sm"
                >
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <p className="flex items-center gap-2 font-medium">
                      {t("clipLabel", { order: job.clipOrder })}
                      <span className="font-mono text-xs font-normal text-muted-foreground">
                        {job.id.slice(0, 6)}
                      </span>
                      <Badge
                        variant={
                          job.status === "failed"
                            ? "destructive"
                            : job.status === "completed"
                              ? "default"
                              : "secondary"
                        }
                        className="capitalize"
                      >
                        {job.status === "rendering"
                          ? `${job.progress}%`
                          : job.status === "queued" ||
                              job.status === "completed" ||
                              job.status === "failed" ||
                              job.status === "cancelled"
                            ? t(`export.jobStatus.${job.status}`)
                            : job.status}
                      </Badge>
                    </p>
                    {job.error && (
                      <p className="text-xs text-destructive">{job.error}</p>
                    )}
                    {job.status === "rendering" && (
                      <Progress
                        className="h-1.5"
                        value={job.progress}
                        aria-label={t("export.jobProgress", {
                          label: t("clipLabel", { order: job.clipOrder }),
                        })}
                      />
                    )}
                  </div>
                  {job.status === "completed" ? (
                    <div className="flex shrink-0 items-center gap-1.5">
                      <Button size="sm" variant="outline" asChild>
                        <a
                          href={`${job.endpoint}/exports/${job.id}/file`}
                          download
                          onClick={() => { if (userId) void trackClipExport({ userId, surface: "editor_queue", format: "queued_render" }); }}
                        >
                          <Download />
                          {t("export.download")}
                        </a>
                      </Button>
                    </div>
                  ) : (
                    (job.status === "queued" || job.status === "rendering") && (
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label={t("export.cancelJob", {
                          label: t("clipLabel", { order: job.clipOrder }),
                        })}
                        onClick={async () => {
                          try {
                            await editorRequest(
                              `${job.endpoint}/exports/${job.id}`,
                              "DELETE",
                            );
                            toast.info(t("export.cancellationRequested"));
                            await refresh();
                          } catch (e) {
                            setError(editorMessage(t, (e as Error).message));
                          }
                        }}
                      >
                        <X />
                      </Button>
                    )
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}, (prev, next) =>
  !prev.open &&
  !next.open &&
  prev.taskId === next.taskId &&
  prev.clip.id === next.clip.id &&
  prev.setOpen === next.setOpen,
);
