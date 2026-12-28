"use client";
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  AlertIcon, CheckIcon, CloseIcon, CloudIcon, DownloadIcon, LoadingIcon, MonitorIcon, SaveIcon,
} from "@/components/icons";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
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
import type { WorkflowMeta } from "@/lib/workflows";
export interface ClipSummary {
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
  clipId: string;
  clipOrder: number;
}
interface Props {
  open: boolean;
  setOpen: (open: boolean) => void;
  taskId: string;
  clip: ClipSummary;
  clips: ClipSummary[];
  doc: EditDocument;
  asset: EditorState;
  save: () => Promise<void>;
  /** Called once an export is saved back to a clip (updating its filename / published video). */
  onClipApplied?: (
    clipId: string,
    filename: string,
    appliedRevision?: number | null,
  ) => void | Promise<void>;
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
  clips,
  doc,
  asset,
  save,
  onClipApplied,
}: Props) {
  const t = useTranslations("editor");
  const userId = useSession().data?.user?.id;
  const [preset, setPreset] = useState("tiktok"),
    [mode, setMode] = useState("server"),
    [applyToClip, setApplyToClip] = useState(false),
    [applyingJobId, setApplyingJobId] = useState<string | null>(null),
    [progress, setProgress] = useState<number | null>(null),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState("");
  const [browserSupport, setBrowserSupport] = useState<{
    supported: boolean;
    kind: "background" | "mp4" | "opus";
  } | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]),
    [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const notifiedApplied = useRef<Set<string>>(new Set());
  const onClipAppliedRef = useRef(onClipApplied);
  onClipAppliedRef.current = onClipApplied;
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
  // One refresh is one editor GET per clip. Ticks must not stack up behind a
  // slow response, or each one adds another burst for the backend.
  const [flight] = useState(singleFlight);
  const load = useCallback(async (signal: AbortSignal) => {
    const results = await Promise.allSettled(
      clips.map(async (c) => {
        const url = `/api/tasks/${taskId}/clips/${c.id}/editor`;
        const state = await editorRequest<EditorState>(url, "GET", undefined, signal);
        return {
          clipId: c.id,
          jobs: (state.jobs || []).map((job) => ({
            ...job,
            endpoint: url,
            clipId: c.id,
            clipOrder: c.clip_order,
          })),
        };
      }),
    );
    // Closed or unmounted while this was loading.
    if (signal.aborted) return;
    const byClip = new Map<string, Job[]>();
    for (const r of results) {
      if (r.status === "fulfilled") byClip.set(r.value.clipId, r.value.jobs);
    }
    if (!byClip.size) return;
    // Merge fulfilled clips into previous queue so a transient failure on one clip doesn't wipe its jobs.
    setJobs((previous) => {
      const merged: Job[] = [];
      for (const c of clips) {
        const fresh = byClip.get(c.id);
        if (fresh !== undefined) merged.push(...fresh);
        else merged.push(...previous.filter((j) => j.clipId === c.id));
      }
      return merged;
    });
    for (const clipJobs of byClip.values()) {
      for (const job of clipJobs) {
        if (
          job.status === "completed" &&
          job.applied &&
          job.filename &&
          !notifiedApplied.current.has(job.id)
        ) {
          notifiedApplied.current.add(job.id);
          void onClipAppliedRef.current?.(job.clipId, job.filename, job.applied_revision ?? null);
        }
      }
    }
  }, [clips, taskId]);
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
  const start = async (batch: boolean) => {
    setBusy(true);
    setError(null);
    const control = new AbortController();
    controller.current = control;
    try {
      await save();
      if (mode === "browser" && !batch) {
        setProgress(0);
        await exportDraft(
          `${endpoint}/media/clean.mp4`,
          doc,
          asset,
          preset,
          control.signal,
          setProgress,
          { taskId },
        );
        if (userId) void trackClipExport({ userId, surface: "editor", format: preset });
        toast.success(t("export.exported"));
      } else {
        for (const c of batch ? clips : [clip]) {
          control.signal.throwIfAborted();
          setMessage(t("export.preparingClip", { order: c.clip_order }));
          const url = `/api/tasks/${taskId}/clips/${c.id}/editor`;
          const state =
            c.id === clip.id ? asset : await readyEditor(url, control.signal);
          control.signal.throwIfAborted();
          await editorRequest(
            `${url}/exports`,
            "POST",
            {
              basis: state.basis,
              preset,
              document: c.id === clip.id ? doc : state.draft.document,
              // Only overwrite the active clip when explicitly requested; batch exports never overwrite other clips.
              apply_to_clip: !batch && applyToClip,
            },
            control.signal,
          );
        }
        await refresh();
        toast.success(
          batch ? t("export.queuedAll") : t("export.backgroundStarted"),
        );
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
      setMessage("");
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
      Icon: CloudIcon,
      title: t("export.background"),
      detail: t("export.backgroundDetail"),
      disabled: busy,
    },
    {
      id: "browser",
      Icon: MonitorIcon,
      title: t("export.onDevice"),
      detail: refusal
        ? refusalText(refusal)
        : browserSupport
          ? t(`export.browser.${browserSupport.kind}`)
          : t("export.checking"),
      disabled: busy || !!refusal || !browserSupport?.supported,
    },
  ];
  const applyControl = useRef<AbortController | null>(null);
  useEffect(() => () => applyControl.current?.abort(), []);
  const applyJob = async (job: Job) => {
    applyControl.current?.abort();
    const control = new AbortController();
    applyControl.current = control;
    setApplyingJobId(job.id);
    setError(null);
    try {
      const response = await editorRequest<{
        id?: string;
        status?: string;
        applied?: boolean;
        filename?: string;
        applied_revision?: number | null;
        error?: string;
      }>(`${job.endpoint}/exports/${job.id}/apply`, "POST", undefined, control.signal);
      let appliedFilename = response.filename;
      let appliedRevision = response.applied_revision ?? null;
      if (!response.applied && response.id) {
        const startedAt = Date.now();
        for (;;) {
          control.signal.throwIfAborted();
          const status = await editorRequest<{
            status: string;
            filename?: string;
            applied_revision?: number | null;
            error?: string;
          }>(`${job.endpoint}/exports/${response.id}`, "GET", undefined, control.signal);
          if (status.status === "failed" || status.status === "cancelled") {
            throw new Error(status.error || "Could not save export to clip.");
          }
          if (status.status === "completed") {
            appliedFilename = status.filename;
            appliedRevision = status.applied_revision ?? null;
            break;
          }
          if (Date.now() - startedAt > 600_000) {
            throw new Error("Saving to clip is taking longer than expected. Refresh to check status.");
          }
          await abortableSleep(1500, control.signal);
        }
      }
      if (!appliedFilename) throw new Error("Could not save export to clip.");
      notifiedApplied.current.add(job.id);
      setJobs((prev) =>
        prev.map((j) =>
          j.id === job.id && j.endpoint === job.endpoint
            ? { ...j, applied: true, filename: appliedFilename, applied_revision: appliedRevision }
            : j,
        ),
      );
      await onClipAppliedRef.current?.(job.clipId, appliedFilename, appliedRevision);
      toast.success(t("export.clipSaved"));
    } catch (e) {
      if (!control.signal.aborted) {
        setError(editorMessage(t, (e as Error).message));
      }
    } finally {
      if (applyControl.current === control) {
        applyControl.current = null;
        setApplyingJobId(null);
      }
    }
  };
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
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-xl bg-muted p-4 text-sm">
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
                  "rounded-xl p-3 text-left transition-colors outline-none hover:bg-muted focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50",
                  mode === id && "bg-accent hover:bg-accent",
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
          {mode === "server" && (
            <div className="flex items-start gap-2.5 rounded-xl bg-muted p-3 text-sm">
              <Checkbox
                id="export-apply-to-clip"
                checked={applyToClip}
                disabled={busy}
                onCheckedChange={(checked) => setApplyToClip(checked === true)}
                className="mt-0.5"
              />
              <div className="space-y-0.5">
                <Label htmlFor="export-apply-to-clip" className="cursor-pointer font-medium">
                  {t("export.applyToClip")}
                </Label>
                <p className="text-xs text-muted-foreground">
                  {t("export.applyToClipHint")}
                </p>
              </div>
            </div>
          )}
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertIcon />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {busy ? (
          <div className="space-y-2 rounded-xl bg-muted p-3">
            <div className="flex items-center justify-between text-sm">
              <span className="flex items-center gap-2">
                <LoadingIcon className="size-4 animate-spin" />
                {progress !== null
                  ? t("export.exporting", { progress })
                  : message || t("export.savingDraft")}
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
            {clips.length > 1 && (
              <Button variant="outline" onClick={() => void start(true)}>
                {t("export.exportAll", { count: clips.length })}
              </Button>
            )}
            <Button
              disabled={mode === "browser" && (!!refusal || !browserSupport?.supported)}
              onClick={() => void start(false)}
              className="sm:flex-1"
            >
              <DownloadIcon />
              {t("export.exportClip")}
            </Button>
          </div>
        )}
        {jobs.length > 0 && (
          <div className="space-y-2 pt-2">
            <h3 className="text-sm font-semibold">{t("export.queue")}</h3>
            <ul className="rounded-xl bg-muted">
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
                      {job.applied ? (
                        <Badge variant="secondary" className="gap-1">
                          <CheckIcon className="size-3" />
                          {t("export.savedToClip")}
                        </Badge>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={applyingJobId === job.id}
                          onClick={() => void applyJob(job)}
                        >
                          {applyingJobId === job.id ? (
                            <LoadingIcon className="animate-spin" />
                          ) : (
                            <SaveIcon />
                          )}
                          {applyingJobId === job.id
                            ? t("export.savingToClip")
                            : t("export.saveToClip")}
                        </Button>
                      )}
                      <Button size="sm" variant="outline" asChild>
                        <a
                          href={`${job.endpoint}/exports/${job.id}/file`}
                          download
                          onClick={() => { if (userId) void trackClipExport({ userId, surface: "editor_queue", format: "queued_render" }); }}
                        >
                          <DownloadIcon />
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
                        <CloseIcon />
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
