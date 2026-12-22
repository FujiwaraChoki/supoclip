"use client";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  ChevronDown,
  CloudOff,
  Download,
  Film,
  HardDrive,
  History,
  Keyboard,
  Layers,
  Loader2,
  MoreHorizontal,
  RefreshCw,
  Redo2,
  RotateCcw,
  Save,
  Undo2,
} from "lucide-react";
import { toast } from "sonner";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { downloadBlob, getClipUrl } from "@/lib/clip-actions";
import type { EditorJourney } from "@/lib/editor/journey";
import { trackClipExport } from "@/lib/clip-export-tracking";
import { useSession } from "@/lib/auth-client";
import {
  clamp,
  editDuration,
  locate,
  outputTime,
  trimSegment,
  splitSegment,
  timecode,
} from "@/lib/editor/document";
import { editRange } from "@/lib/editor/range";
import { cn } from "@/lib/utils";
import type { TextDraft } from "@/lib/editor/render";
import { editorRequest, useEditor } from "./use-editor";
import { Preview } from "./preview";
import { VersionHistory } from "./version-history";
import { Timeline } from "./timeline";
import { Inspector, type InspectorTab } from "./inspector";
import { ExportPanel, readyEditor, type ClipSummary } from "./export-panel";
import { partTitle, ViralityScore } from "@/components/app/clip-wall";
import { AIPrompt } from "./ai-prompt";
import {
  BrowserBackupsDialog,
  RebuildDialog,
  SourceIncompleteAlert,
  downloadPreviousDraft,
} from "./editor-recovery";
import { draftCacheKey, pruneDrafts } from "@/lib/editor/draft-cache";
import { createPreviewFxAudio } from "@/lib/fx/audio-preview";
import { usePathname, useRouter } from "next/navigation";
import { taskDetailKeys } from "@/lib/queries/task-detail";
import { FeatureTourHost } from "@/components/feature-tour";
import { FX_LANE_HEIGHT, removeFxCue } from "./fx-track";
import { MUSIC_LANE_HEIGHT } from "./music-track";
import { editorMessage, editorStatus, Keys, Panel, ToolButton } from "./studio-ui";

const INSPECTOR_TABS: readonly InspectorTab[] = ["captions", "style", "framing", "broll", "audio", "effects", "edits"];
const isInspectorTab = (id: string): id is InspectorTab => (INSPECTOR_TABS as readonly string[]).includes(id);

export const SHORTCUTS: [string[], string][] = [
  [["space"], "shortcuts.playPause"],
  [["←", "→"], "shortcuts.frames"],
  [["shift", "←", "→"], "shortcuts.jump"],
  [["↑", "↓"], "shortcuts.cuts"],
  [["Home", "End"], "shortcuts.bounds"],
  [["M"], "timeline.mark"],
  [["Esc"], "timeline.clearRange"],
  [["I"], "shortcuts.setIn"],
  [["O"], "shortcuts.setOut"],
  [["S"], "shortcuts.split"],
  [["Delete"], "shortcuts.removeSelection"],
  [["mod", "J"], "shortcuts.aiPrompt"],
  [["mod", "Z"], "shortcuts.undo"],
  [["mod", "shift", "Z"], "shortcuts.redo"],
  [["mod", "S"], "shortcuts.save"],
];

// Widgets that own these keys natively; the editor shortcuts must not steal them.
const WIDGET_KEYS: Record<string, string[]> = {
  "[role=tab],[role=radio]": ["arrowleft", "arrowright", "arrowup", "arrowdown", "home", "end", " "],
  "[role=slider],[role=listbox],[role=combobox]": ["arrowleft", "arrowright", "arrowup", "arrowdown", "home", "end"],
  "[role=switch],[role=checkbox]": [" "],
};

function abortableDelay(ms: number, signal?: AbortSignal): Promise<void> {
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

/** "Part 2 · The bank calls back" for series parts, else the hook title, else "Clip n". */
export function clipPickerLabel(t: ReturnType<typeof useTranslations<"editor">>, clip: ClipSummary) {
  if (clip.workflow_role === "part" && clip.part_number) {
    const title = partTitle(clip);
    return title ? t("partClipLabel", { n: clip.part_number, title }) : t("partLabel", { n: clip.part_number });
  }
  return clip.hook_title?.trim() || t("clipLabel", { order: clip.clip_order });
}

const TIMELINE_OPEN_KEY = "supoclip.studio.timelineOpen";
function readTimelineOpen(): boolean {
  try {
    return window.localStorage.getItem(TIMELINE_OPEN_KEY) === "1";
  } catch {
    return false;
  }
}
function rememberTimelineOpen(open: boolean) {
  try {
    if (open) window.localStorage.setItem(TIMELINE_OPEN_KEY, "1");
    else window.localStorage.removeItem(TIMELINE_OPEN_KEY);
  } catch {
    // Private windows can refuse storage; the timeline still opens and closes.
  }
}

interface Props {
  taskId: string;
  journey?: EditorJourney;
  title: string;
  clips: ClipSummary[];
  clip: ClipSummary;
  onSelect: (id: string) => void;
  refreshClips: (id?: string) => Promise<void>;
}
export function EditorWorkspace({
  taskId,
  journey,
  title,
  clips,
  clip,
  onSelect,
  refreshClips,
}: Props) {
  // The studio hosts its own tour: it never leaves this page, so there is nowhere to navigate to.
  const tourPathname = usePathname() ?? "";
  const queryClient = useContext(QueryClientContext);
  const tourNavigate = useCallback(() => {}, []);
  const t = useTranslations("editor");
  const router = useRouter();
  const userId = useSession().data?.user?.id;
  const endpoint = `/api/tasks/${taskId}/clips/${clip.id}/editor`;
  const editor = useEditor(endpoint, journey),
    doc = editor.document,
    asset = editor.asset;
  const [tab, setTab] = useState<InspectorTab>("captions"),
    [segmentIndex, setSegmentIndex] = useState(0),
    [sourceTime, setTime] = useState(0);
  // The preview leads; the timeline opens when asked, or when a tool needs it.
  const [timelineCollapsed, setTimelineCollapsed] = useState(() => !readTimelineOpen());
  // Someone who works on the timeline keeps it open for the next clip.
  const toggleTimeline = useCallback((collapsed: boolean) => {
    setTimelineCollapsed(collapsed);
    rememberTimelineOpen(!collapsed);
  }, []);
  const timelineRef = useRef<HTMLDivElement>(null);
  const timelineWasCollapsed = useRef(timelineCollapsed);
  useEffect(() => {
    if (timelineWasCollapsed.current && !timelineCollapsed) timelineRef.current?.scrollIntoView?.({ block: "nearest" });
    timelineWasCollapsed.current = timelineCollapsed;
  }, [timelineCollapsed]);
  // Paint timeline typing immediately without adding a history/save entry per key.
  const [timelineTextDraft, setTimelineTextDraft] = useState<TextDraft>();
  const [seekRequest, setSeekRequest] = useState({ time: 0, nonce: 0 });
  const [mark, setMark] = useState<number | null>(null);
  useEffect(() => setMark(null), [doc?.segments]);
  const [exportOpen, setExportOpen] = useState(false),
    [helpOpen, setHelpOpen] = useState(false),
    [restoreOpen, setRestoreOpen] = useState(false),
    [versionsOpen, setVersionsOpen] = useState(false),
    [reloadOpen, setReloadOpen] = useState(false),
    [rebuildOpen, setRebuildOpen] = useState(false),
    [backupsOpen, setBackupsOpen] = useState(false);
  const combineControlRef = useRef<AbortController | null>(null);
  const pauseRef = useRef<(() => void) | null>(null);
  const initializedTimeRef = useRef<string | null>(null);
  // Older releases kept every opened clip's full undo history in this
  // browser. Shrink those copies; unsaved changes always stay.
  useEffect(() => {
    pruneDrafts({ keep: draftCacheKey(endpoint) });
  }, [endpoint]);
  useEffect(() => () => {
    combineControlRef.current?.abort();
  }, []);
  const [selected, setSelected] = useState<string[]>([]),
    [combining, setCombining] = useState(false);
  const [brollId, setBrollId] = useState<string | null>(null);
  // The dynamic-edit cue selected on the FX lane (stored id); forgotten once the cue is gone (deleted, re-planned).
  const [selectedCue, setSelectedCue] = useState<string | null>(null);
  const fxCueId = selectedCue && doc?.fx?.cues.some((cue) => cue.id === selectedCue) ? selectedCue : null;
  const [clipsOpen, setClipsOpen] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const savedPlayer = useRef<HTMLVideoElement | null>(null);
  const savedUrl = getClipUrl(clip.video_url || `/tasks/${taskId}/clips/${clip.id}/file`, `${clip.filename}-edit-${editor.appliedRevision}`);
  const index = doc ? Math.min(segmentIndex, Math.max(0, doc.segments.length - 1)) : 0;
  // "Analyse face" finished: pick up the new face track and matte so the preview draws them (the draft is kept).
  const { refreshAsset } = editor;
  const refreshFxAnalysis = useCallback(() => {
    void refreshAsset().catch(() => {});
  }, [refreshAsset]);
  const pausePreview = useCallback(() => {
    if (pauseRef.current) pauseRef.current();
    else videoRef.current?.pause();
  }, []);
  const segment = doc?.segments[index];
  const time = segment ? clamp(sourceTime, segment.start, segment.end) : 0;
  const playhead = doc ? outputTime(doc, index, time) : 0;
  const timeRef = useRef(time);
  timeRef.current = time;
  const docRef = useRef(doc);
  docRef.current = doc;
  const indexRef = useRef(index);
  indexRef.current = index;
  const markRef = useRef(mark);
  markRef.current = mark;
  const seekNonceRef = useRef(0);
  const seek = useCallback((value: number) => {
    setTime(value);
    setSeekRequest({ time: value, nonce: ++seekNonceRef.current });
  }, []);
  // Start the playhead on the first kept segment once a clip's draft loads (e.g. trimmed intros).
  useEffect(() => {
    if (!doc || initializedTimeRef.current === endpoint) return;
    initializedTimeRef.current = endpoint;
    const first = doc.segments[0];
    if (first && first.start > 0) {
      setTime(first.start);
      setSeekRequest({ time: first.start, nonce: ++seekNonceRef.current });
    }
  }, [doc, endpoint]);
  const navigate = useCallback((command: number | "home" | "end" | "arrowup" | "arrowdown") => {
    const currentDoc = docRef.current;
    const currentIndex = indexRef.current;
    if (!currentDoc?.segments[currentIndex]) return;
    pausePreview();
    const video = videoRef.current;
    const source = video?.currentTime ?? timeRef.current;
    let at: number;
    if (typeof command === "number") {
      at = outputTime(currentDoc, currentIndex, source) + command;
    } else if (command === "arrowup") {
      // Up goes to this segment's start, then to the previous cut.
      const atStart = source <= currentDoc.segments[currentIndex].start + 1e-5;
      const previous = atStart && currentIndex > 0 ? currentIndex - 1 : currentIndex;
      at = outputTime(currentDoc, previous, currentDoc.segments[previous].start);
    } else if (command === "arrowdown") {
      at = outputTime(currentDoc, currentIndex, currentDoc.segments[currentIndex].end);
    } else {
      at = command === "home" ? 0 : editDuration(currentDoc);
    }
    const target = locate(currentDoc, at);
    setSegmentIndex(target.index);
    seek(target.source);
  }, [pausePreview, seek]);
  const toggleMark = useCallback(() => {
    setTimelineCollapsed(false);
    if (markRef.current !== null) {
      setMark(null);
      return;
    }
    const currentDoc = docRef.current;
    const currentIndex = indexRef.current;
    if (!currentDoc?.segments[currentIndex]) return;
    pausePreview();
    const video = videoRef.current;
    const at = video?.currentTime ?? timeRef.current;
    setTime(at);
    setMark(outputTime(currentDoc, currentIndex, at));
  }, [pausePreview]);
  // Prefer the current occurrence of repeated footage. A trimmed word or
  // cutaway may only have a later portion left in the edit.
  const seekSource = useCallback(
    (value: number, end = value + 0.001) => {
      const currentDoc = docRef.current;
      const currentIndex = indexRef.current;
      if (!currentDoc?.segments[currentIndex]) return;
      const overlaps = (s: typeof currentDoc.segments[number]) => s.start < end && value < s.end;
      const target = overlaps(currentDoc.segments[currentIndex]) ? currentIndex : currentDoc.segments.findIndex(overlaps);
      if (target < 0) return;
      setSegmentIndex(target);
      seek(Math.max(currentDoc.segments[target].start, value));
    },
    [seek],
  );
  const { update: updateEditor, save: saveEditor, undo: undoEditor, redo: redoEditor } = editor;
  const jump = useCallback((at: number, draft = docRef.current) => {
    if (!draft) return;
    pausePreview();
    const target = locate(draft, at);
    setSegmentIndex(target.index);
    seek(target.source);
  }, [pausePreview, seek]);
  const cut = useCallback((range: { start: number; end: number }, mode: "keep" | "remove") => {
    const current = docRef.current;
    if (!current) return;
    const next = editRange(current, range, mode);
    if (typeof next === "string") {
      toast.error(t(`timeline.${next}`));
      return;
    }
    if (next === current) return;
    updateEditor(() => next);
    jump(mode === "keep" ? 0 : range.start, next);
    setBrollId(null);
    setSelectedCue(null);
  }, [jump, t, updateEditor]);
  const showFraming = useCallback(() => setTab("framing"), []);
  const split = useCallback(() => {
    const currentDoc = docRef.current;
    const currentIndex = indexRef.current;
    if (!currentDoc) return;
    const at = videoRef.current?.currentTime ?? timeRef.current;
    const next = splitSegment(currentDoc, currentIndex, at);
    if (next === currentDoc) return;
    updateEditor(current => ({ ...current, segments: next.segments }));
    setSegmentIndex(currentIndex + 1);
    setTime(at);
  }, [updateEditor]);
  const addBrollTab = useCallback(() => setTab("broll"), []);
  const selectBroll = useCallback((id: string | null) => {
    setBrollId(id);
    if (id) {
      setTimelineCollapsed(false);
      setSelectedCue(null);
      setTab("broll");
    }
  }, []);
  const selectFxCue = useCallback((id: string | null) => {
    setSelectedCue(id);
    if (id) {
      setTimelineCollapsed(false);
      setBrollId(null);
    }
  }, []);
  const openFxCue = useCallback((id: string) => {
    setSelectedCue(id);
    setTab("edits");
  }, []);
  const openInspectorTab = useCallback((id: string) => {
    if (isInspectorTab(id)) setTab(id);
    // The tour's next step points at the lane inside the timeline.
    if (id === "edits") setTimelineCollapsed(false);
  }, []);
  const [leaveTarget, setLeaveTarget] = useState<string | null>(null);
  const [returnAfterSave, setReturnAfterSave] = useState(false);
  const leave = useCallback((target: string) => {
    void queryClient?.invalidateQueries({ queryKey: taskDetailKeys.detail(taskId) });
    if (target === "results") router.push(`/tasks/${taskId}`);
    else onSelect(target);
  }, [onSelect, queryClient, router, taskId]);
  const switchClip = (target: string) => {
    setClipsOpen(false);
    if (target === clip.id) return;
    if (editor.videoChanged || editor.savingVideo) {
      pausePreview();
      setReturnAfterSave(editor.savingVideo);
      setLeaveTarget(target);
    } else leave(target);
  };
  useEffect(() => {
    if (!returnAfterSave || !leaveTarget || editor.savingVideo) return;
    setReturnAfterSave(false);
    if (!editor.videoChanged && !editor.videoError) leave(leaveTarget);
  }, [returnAfterSave, leaveTarget, editor.savingVideo, editor.videoChanged, editor.videoError, leave]);
  const saveVideo = editor.saveVideo;
  const canSave = !!doc && !asset?.sourceIncomplete && editor.videoChanged && !editor.savingVideo;
  const videoSaved = editor.appliedRevision > 0 && !editor.videoChanged && !editor.savingVideo;
  const wasSaving = useRef(false);
  useEffect(() => {
    if (wasSaving.current && videoSaved) {
      if (!leaveTarget) toast.success(t("video.saved"));
      void queryClient?.invalidateQueries({ queryKey: taskDetailKeys.detail(taskId) });
    }
    wasSaving.current = editor.savingVideo;
  }, [editor.savingVideo, videoSaved, leaveTarget, queryClient, t, taskId]);
  const combine = async () => {
    combineControlRef.current?.abort();
    const control = new AbortController();
    combineControlRef.current = control;
    setCombining(true);
    try {
      await editor.save();
      control.signal.throwIfAborted();
      for (const id of selected)
        await readyEditor(`/api/tasks/${taskId}/clips/${id}/editor`, control.signal);
      control.signal.throwIfAborted();
      const result = await editorRequest<{
        id: string;
        anchor_clip_id: string;
      }>(`/api/tasks/${taskId}/editor/combine`, "POST", { clip_ids: selected }, control.signal);
      const started = Date.now();
      let combinedId = "";
      while (!combinedId) {
        control.signal.throwIfAborted();
        const job = await editorRequest<{
          status: string;
          clip_id?: string;
          error?: string;
        }>(
          `/api/tasks/${taskId}/clips/${result.anchor_clip_id}/editor/exports/${result.id}`,
          "GET",
          undefined,
          control.signal,
        );
        if (job.status === "failed" || job.status === "cancelled")
          throw new Error(job.error || "Combine cancelled");
        if (job.clip_id) combinedId = job.clip_id;
        else {
          if (Date.now() - started > 600_000)
            throw new Error(
              "The combine is still running in the export queue. Refresh your clips when it completes.",
            );
          await abortableDelay(1500, control.signal);
        }
      }
      await refreshClips(combinedId);
      toast.success(t("workspace.combined"));
    } catch (e) {
      if (!control.signal.aborted) toast.error(editorMessage(t, (e as Error).message));
    } finally {
      if (combineControlRef.current === control) combineControlRef.current = null;
      setCombining(false);
    }
  };
  const shortcutStateRef = useRef({
    brollId,
    fxCueId,
    asset,
    clipsOpen,
    helpOpen,
    exportOpen,
    restoreOpen,
    reloadOpen,
    rebuildOpen,
    backupsOpen,
    versionsOpen,
    leaveTarget,
    t,
  });
  shortcutStateRef.current = {
    brollId,
    fxCueId,
    asset,
    clipsOpen,
    helpOpen,
    exportOpen,
    restoreOpen,
    reloadOpen,
    rebuildOpen,
    backupsOpen,
    versionsOpen,
    leaveTarget,
    t,
  };
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      const key = event.key.toLowerCase();
      if (event.defaultPrevented || event.isComposing || event.altKey) return;
      const s = shortcutStateRef.current;
      const currentDoc = docRef.current;
      const currentAsset = s.asset;
      const modalOpen =
        s.leaveTarget ||
        s.helpOpen ||
        s.exportOpen ||
        s.restoreOpen ||
        s.reloadOpen ||
        s.rebuildOpen ||
        s.backupsOpen ||
        s.versionsOpen ||
        Boolean(target.closest("[role=dialog]"));
      if (modalOpen || !currentDoc || !currentAsset) return;
      if (event.metaKey || event.ctrlKey) {
        if (key === "s") {
          event.preventDefault();
          if (event.repeat) return;
          target.blur();
          if (!currentAsset.sourceIncomplete) void saveVideo();
          return;
        }
        // Keep native undo/redo inside text fields and menus, but allow editor undo/redo from sliders, tabs, and selects.
        if (target.closest("input,textarea,[contenteditable=true],[role=menu],[role=menuitem]")) return;
        if (key === "z") {
          event.preventDefault();
          if (event.shiftKey) redoEditor();
          else undoEditor();
          return;
        }
        if (key === "y") {
          event.preventDefault();
          redoEditor();
          return;
        }
        return;
      }
      if (
        s.clipsOpen ||
        target.closest("input,textarea,select,[contenteditable=true],[role=menu],[role=menuitem]") ||
        Object.entries(WIDGET_KEYS).some(
          ([selector, keys]) => target.closest(selector) && keys.includes(key),
        )
      )
        return;
      const segment = currentDoc.segments[indexRef.current];
      if (!segment) return;
      if (savedPlayer.current && !event.metaKey && !event.ctrlKey) {
        const player = savedPlayer.current;
        if (event.code === "Space") {
          event.preventDefault();
          if (player.paused) void player.play().catch(() => {});
          else player.pause();
        } else if (key === "arrowleft" || key === "arrowright") {
          event.preventDefault();
          player.pause();
          player.currentTime += (key === "arrowleft" ? -1 : 1) * (event.shiftKey ? 1 : 1 / currentAsset.fps);
        }
        return;
      }
      if (event.code === "Space") {
        event.preventDefault();
        // The transport shows Play or Pause. Ask the button, not the video: during a freeze the video is paused
        // while the preview keeps playing.
        document
          .querySelector<HTMLButtonElement>(
            `button[aria-label="${CSS.escape(s.t("preview.play"))}"],button[aria-label="${CSS.escape(s.t("preview.pause"))}"]`,
          )
          ?.click();
      }
      if (key === "arrowleft" || key === "arrowright") {
        event.preventDefault();
        navigate((key === "arrowleft" ? -1 : 1) * (event.shiftKey ? 1 : 1 / Math.max(1, currentAsset.fps)));
      }
      if (key === "home" || key === "end" || key === "arrowup" || key === "arrowdown") {
        event.preventDefault();
        navigate(key);
      }
      if (key === "m" && !event.repeat) {
        event.preventDefault();
        toggleMark();
      }
      if (key === "escape") setMark(null);
      if (key === "i" || key === "o") {
        event.preventDefault();
        setTimelineCollapsed(false);
        const at = videoRef.current?.currentTime ?? timeRef.current;
        updateEditor(d => trimSegment(d, segment.id, key === "i" ? "start" : "end", at, currentAsset.duration));
      }
      if (key === "s") {
        event.preventDefault();
        setTimelineCollapsed(false);
        split();
      }
      if ((key === "delete" || key === "backspace") && s.brollId) {
        event.preventDefault();
        const id = s.brollId;
        updateEditor((d) => ({ ...d, broll: (d.broll ?? []).filter((b) => b.id !== id) }));
        setBrollId(null);
      } else if ((key === "delete" || key === "backspace") && s.fxCueId) {
        // An auto edit goes to `suppressed` so re-planning never brings it back; undo restores it.
        event.preventDefault();
        const id = s.fxCueId;
        updateEditor((d) => removeFxCue(d, id));
        setSelectedCue(null);
      }
      if (key === "?") setHelpOpen(true);
    };
    window.addEventListener("keydown", handle);
    return () => window.removeEventListener("keydown", handle);
  }, [navigate, redoEditor, saveVideo, split, toggleMark, undoEditor, updateEditor]);
  const previewFooter = useMemo(
    () =>
      doc && asset?.aiEditing ? (
        <AIPrompt
          endpoint={endpoint}
          basis={asset.basis}
          initialUsage={asset.aiEditUsage}
          doc={doc}
          playheadRef={timeRef}
          update={updateEditor}
          undo={undoEditor}
        />
      ) : null,
    [asset?.aiEditUsage, asset?.aiEditing, asset?.basis, doc, endpoint, undoEditor, updateEditor],
  );
  const saved = editor.status === "All changes saved",
    saving = editor.status === "Saving…";
  const shortcutKey = (key: string) =>
    key === "space" ? t("keys.space") : key === "shift" ? t("keys.shift") : key === "mod" ? t("keys.mod") : key;
  return (
    <div data-editor-studio="" className="flex h-dvh flex-col overflow-hidden bg-stone-100 dark:bg-stone-950">
      <header className="flex shrink-0 flex-wrap items-center gap-x-1 gap-y-1 px-2 py-2 sm:gap-x-2 sm:px-3 lg:h-14 lg:flex-nowrap lg:py-0">
        <Button variant="ghost" size="icon" className="rounded-full" aria-label={t("editPage.back")}
          onClick={() => switchClip("results")}>
          <ArrowLeft />
        </Button>
        <div className="flex min-w-0 flex-1 items-center gap-2 max-lg:basis-[calc(100%-3rem)]">
          <h1 className="min-w-0 truncate text-sm font-semibold max-sm:sr-only">{title}</h1>
          {clips.length > 1 && (
            <>
              <span aria-hidden className="text-muted-foreground max-sm:hidden">/</span>
              <Popover open={clipsOpen} onOpenChange={setClipsOpen}>
                <PopoverTrigger asChild>
                  <Button variant="ghost" size="sm" className="h-8 shrink-0 gap-1.5 rounded-full bg-background px-3 shadow-[0_1px_2px_rgb(0_0_0/0.05)] ring-1 ring-black/[0.06] hover:bg-background/80 dark:ring-white/10" aria-label={t("workspace.switchClip")}>
                    <Film className="size-3.5 text-muted-foreground max-sm:hidden" />
                    <span>{t("clipLabel", { order: clips.findIndex(c => c.id === clip.id) + 1 })}</span>
                    <span className="text-muted-foreground tabular-nums max-[360px]:hidden">
                      {t("workspace.clipOf", { count: clips.length })}
                    </span>
                    <ChevronDown className="opacity-60" />
                  </Button>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-80 p-0">
                  <div className="border-b px-3 py-2 text-xs font-semibold">
                    {t("workspace.clips")} <span className="font-normal text-muted-foreground">{clips.length}</span>
                  </div>
                  <ul aria-label={t("workspace.yourClips")} className="max-h-80 overflow-y-auto p-1">
                    {clips.map((c) => {
                      const current = c.id === clip.id,
                        order = selected.indexOf(c.id);
                      return (
                        <li
                          key={c.id}
                          className={cn(
                            "group relative flex items-center gap-2.5 rounded-md px-2 py-1.5 hover:bg-accent",
                            current && "bg-accent",
                          )}
                        >
                          <span aria-hidden className="grid h-8 w-6 shrink-0 place-items-center rounded-md bg-muted text-xs tabular-nums">
                            {c.clip_order}
                          </span>
                          <button
                            className="min-w-0 flex-1 text-left outline-none after:absolute after:inset-0 after:rounded-md focus-visible:after:ring-[3px] focus-visible:after:ring-ring/50"
                            onClick={() => {
                              setClipsOpen(false);
                              void switchClip(c.id);
                            }}
                            aria-pressed={current}
                            aria-label={t("workspace.editClip", { order: c.clip_order })}
                          >
                            <span className="flex items-center justify-between gap-2 text-xs">
                              <span className="min-w-0 truncate font-medium">{current && doc ? doc.hookTitle?.trim() || t("clipLabel", { order: c.clip_order }) : clipPickerLabel(t, c)}</span>
                              <span className="text-muted-foreground tabular-nums">{timecode(current && doc ? editDuration(doc) : c.duration)}</span>
                            </span>
                            <span className="block truncate text-xs text-muted-foreground">
                              {c.text || t("workspace.storyFallback")}
                            </span>
                          </button>
                          <Checkbox
                            aria-label={t("workspace.selectClip", { order: c.clip_order })}
                            title={t("workspace.selectToCombine")}
                            checked={order >= 0}
                            onCheckedChange={(checked) =>
                              setSelected((ids) => (checked ? [...ids, c.id] : ids.filter((id) => id !== c.id)))
                            }
                            className="relative z-10 bg-background"
                          />
                        </li>
                      );
                    })}
                  </ul>
                  <div className="space-y-2 border-t p-3">
                    {selected.length >= 2 ? (
                      <Button size="sm" className="w-full" disabled={combining} onClick={() => void combine()}>
                        {combining ? <Loader2 className="animate-spin" /> : <Layers />}
                        {combining ? t("workspace.combining") : t("workspace.combine", { count: selected.length })}
                      </Button>
                    ) : null}
                    <p className="text-xs text-muted-foreground">
                      {selected.length >= 2
                        ? t("workspace.combineHint")
                        : selected.length === 1
                          ? t("workspace.combineOneMore")
                          : t("workspace.combineEmpty")}
                    </p>
                  </div>
                </PopoverContent>
              </Popover>
            </>
          )}
          <ViralityScore clip={clip} compact />
        </div>
        <span
          role="status"
          aria-live="polite"
          className={cn(
            "flex items-center gap-1.5 text-xs text-muted-foreground max-lg:mr-auto max-sm:sr-only",
            editor.error && "text-destructive",
          )}
        >
          {saved && (editor.appliedRevision > 0 || editor.videoChanged) && !editor.savingVideo && !editor.videoError ? (
            <Check className="size-3.5" />
          ) : saving ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : editor.error ? (
            <CloudOff className="size-3.5" />
          ) : null}
          <span>{editor.savingVideo ? t("video.saving") : saved && !editor.videoChanged
            ? (editor.appliedRevision ? t("video.saved") : null)
            : editorStatus(t, editor.status)}</span>
        </span>
        <div className="flex items-center">
          <ToolButton
            label={t("workspace.undo")}
            shortcut={[t("keys.mod"), "Z"]}
            disabled={!editor.canUndo}
            onClick={editor.undo}
          >
            <Undo2 />
          </ToolButton>
          <ToolButton
            label={t("workspace.redo")}
            shortcut={[t("keys.mod"), t("keys.shift"), "Z"]}
            disabled={!editor.canRedo}
            onClick={editor.redo}
          >
            <Redo2 />
          </ToolButton>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label={t("workspace.more")}>
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              <DropdownMenuItem disabled={!doc} onSelect={() => setExportOpen(true)}>
                <Download />
                {t("export.title")}
              </DropdownMenuItem>
              <DropdownMenuItem disabled={!doc || editor.savingVideo} onSelect={() => {
                videoRef.current?.pause();
                savedPlayer.current?.pause();
                setVersionsOpen(true);
              }}>
                <History />{t("versions.title")}
              </DropdownMenuItem>
              <DropdownMenuItem disabled={!doc} onSelect={() => setRestoreOpen(true)}>
                <RotateCcw />
                {t("workspace.restore")}
              </DropdownMenuItem>
              <DropdownMenuItem
                disabled={asset?.status !== "ready" || editor.savingVideo}
                onSelect={() => setRebuildOpen(true)}
              >
                <RefreshCw />
                {t("recovery.rebuild")}
              </DropdownMenuItem>
              {asset?.draftBackup && (
                <DropdownMenuItem
                  onSelect={() =>
                    void downloadPreviousDraft(endpoint, clip.id).catch((e) =>
                      toast.error(editorMessage(t, (e as Error).message)),
                    )
                  }
                >
                  <History />
                  {t("recovery.downloadPrevious")}
                </DropdownMenuItem>
              )}
              <DropdownMenuItem onSelect={() => setBackupsOpen(true)}>
                <HardDrive />
                {t("recovery.browserBackups")}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setHelpOpen(true)}>
                <Keyboard />
                {t("workspace.shortcuts")}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <p className="px-2 py-1.5 text-xs text-muted-foreground">{t("workspace.draftNote")}</p>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        {videoSaved ? (
          <Button className="rounded-full px-3 max-sm:ml-auto sm:px-4" asChild>
            <a href={`${savedUrl}&download=true`}
              download={clip.filename} aria-label={t("video.download")}
              onClick={() => { if (userId) void trackClipExport({ userId, surface: "editor", format: "original" }); }}>
              <Download />{t("export.download")}
            </a>
          </Button>
        ) : (
          <Button className="rounded-full px-3 max-sm:ml-auto sm:px-4" disabled={!canSave} onClick={() => void saveVideo()}
            title={t("workspace.draftNote")}>
            {editor.savingVideo ? <Loader2 className="animate-spin" /> : <Save />}
            {editor.savingVideo ? `${editor.videoProgress}%` : t("video.save")}
          </Button>
        )}
      </header>
      {editor.videoError && !editor.error && (
        <Alert variant="destructive" className="shrink-0 rounded-none border-x-0 py-2">
          <AlertCircle />
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            {t(`video.${editor.videoError}`)}
            {editor.videoError === "conflict" && (
              <Button size="sm" variant="outline" onClick={() => setReloadOpen(true)}>{t("workspace.reloadSaved")}</Button>
            )}
          </AlertDescription>
        </Alert>
      )}
      <Dialog open={!!leaveTarget} onOpenChange={open => {
        if (!open) { setLeaveTarget(null); setReturnAfterSave(false); }
      }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{editor.savingVideo ? t("video.saving") : t("video.leave")}</DialogTitle>
            <DialogDescription>{editor.savingVideo ? t("video.progress", { progress: editor.videoProgress }) : t("workspace.draftNote")}</DialogDescription>
          </DialogHeader>
          {(editor.error || editor.videoError) && (
            <p role="alert" className="text-sm text-destructive">
              {editor.error ? editorMessage(t, editor.error) : t(`video.${editor.videoError ?? "failed"}`)}
            </p>
          )}
          <DialogFooter>
            <Button variant="outline" disabled={editor.savingVideo && !editor.renderingVideo} onClick={async () => {
              setReturnAfterSave(false);
              try {
                await editor.save();
                if (leaveTarget) leave(leaveTarget);
              } catch { toast.error(t("workspace.keepLocal")); }
            }}>{editor.savingVideo ? t("video.background") : t("video.keepDraft")}</Button>
            {!editor.savingVideo && (
              <Button disabled={!canSave} onClick={() => { setReturnAfterSave(true); void saveVideo(); }}>
                {t("video.save")}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {(editor.error || editor.storageError || asset?.sourceIncomplete) && (
        <div className="shrink-0 space-y-2 border-b px-3 py-2 sm:px-4">
          {asset?.sourceIncomplete && !editor.error && (
            <SourceIncompleteAlert
              duration={asset.sourceIncomplete.duration}
              expected={asset.sourceIncomplete.expected}
              onRebuild={() => setRebuildOpen(true)}
            />
          )}
          {editor.error && (
            <Alert variant="destructive" className="border-0 bg-destructive/5 py-2">
              <AlertCircle />
              <AlertDescription className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <span className="mr-auto">{editorMessage(t, editor.error)}</span>
                <span className="flex flex-wrap gap-1">
                  {doc ? (
                    <>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => void editor.save().catch(() => {})}
                      >
                        {t("workspace.retrySave")}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          downloadBlob(
                            new Blob([JSON.stringify(doc, null, 2)], {
                              type: "application/json",
                            }),
                            `supoclip-draft-${clip.id}.json`,
                          )
                        }
                      >
                        {t("workspace.backup")}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setReloadOpen(true)}
                      >
                        {t("workspace.reloadSaved")}
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={async () => {
                        try {
                          await editorRequest(`${endpoint}/prepare`, "POST");
                          window.location.reload();
                        } catch (e) {
                          toast.error(editorMessage(t, (e as Error).message));
                        }
                      }}
                    >
                      {t("workspace.retryPreparation")}
                    </Button>
                  )}
                </span>
              </AlertDescription>
            </Alert>
          )}
          {editor.storageError && (
            <Alert variant="destructive" className="border-0 bg-destructive/5 py-2">
              <AlertCircle />
              <AlertDescription className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <span className="mr-auto">{t("workspace.storageFull")}</span>
                <Button size="sm" variant="outline" onClick={() => setBackupsOpen(true)}>
                  <HardDrive />
                  {t("recovery.manageBackups")}
                </Button>
              </AlertDescription>
            </Alert>
          )}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto lg:contents">
        <div className="flex flex-1 flex-col gap-2 px-2 lg:min-h-0 lg:flex-row">
          {doc && asset?.status === "ready" ? (
            <>
              <main className="flex min-w-0 flex-col lg:min-h-0 lg:flex-1">
                <Preview
                  doc={doc}
                  asset={asset}
                  endpoint={endpoint}
                  segmentIndex={index}
                  savedUrl={savedUrl}
                  savedPlayer={savedPlayer}
                  jump={jump}
                  videoSaved={videoSaved}
                  videoChanged={editor.videoChanged}
                  select={setSegmentIndex}
                  time={time}
                  onTime={setTime}
                  seekRequest={seekRequest}
                  navigate={navigate}
                  textDraft={timelineTextDraft}
                  tab={tab}
                  showFraming={showFraming}
                  update={editor.update}
                  videoRef={videoRef}
                  pauseRef={pauseRef}
                  fxAudio={createPreviewFxAudio}
                  footer={previewFooter}
                />
              </main>
              <div className="shrink-0 lg:w-[320px] xl:w-[360px] 2xl:w-[400px]">
                <Inspector
                  doc={doc}
                  asset={asset}
                  tab={tab}
                  onTabChange={setTab}
                  fxCueId={fxCueId}
                  selectFxCue={selectFxCue}
                  time={time}
                  editTime={playhead}
                  timeRef={timeRef}
                  index={index}
                  jump={jump}
                  cut={cut}
                  split={split}
                  seek={seekSource}
                  update={updateEditor}
                    endpoint={endpoint}
                  brollId={brollId}
                  selectBroll={selectBroll}
                  onFxAnalysisReady={refreshFxAnalysis}
                  save={saveEditor}
                />
              </div>
            </>
          ) : (
            <Panel className="flex min-h-[420px] flex-1 flex-col items-center justify-center p-8 text-center">
              <div className="mb-5 flex size-14 items-center justify-center rounded-full bg-muted">
                {editor.error ? (
                  <AlertCircle className="size-6 text-destructive" />
                ) : (
                  <Film className="size-6 text-muted-foreground" />
                )}
              </div>
              <h2 className="font-display text-xl font-bold">
                {editor.error
                  ? t("workspace.previewBack")
                  : t("workspace.preparingCanvas")}
              </h2>
              <p className="mt-2 max-w-sm text-sm text-muted-foreground">
                {editor.error
                  ? t("workspace.previewBackDetail")
                  : t("workspace.preparingDetail")}
              </p>
              {!editor.error && (
                <Loader2 className="mt-5 size-5 animate-spin text-muted-foreground" />
              )}
            </Panel>
          )}
        </div>
        {doc && asset?.status === "ready" && (
          // Grows by the FX and music lanes (plus their 4 px gaps) when the draft has them.
          <div
            ref={timelineRef}
            // Collapsed, it is one row with the playhead: on phones it stays in reach under the preview.
            className={timelineCollapsed ? "shrink-0 bg-stone-100 p-2 max-lg:sticky max-lg:bottom-0 max-lg:z-20 dark:bg-stone-950" : "shrink-0 p-2 lg:h-[var(--studio-timeline-height)]"}
            style={
              {
                "--studio-timeline-height": `${
                  266 +
                  (doc.hookTitle?.trim() ? 32 : 0) +
                  (doc.fx ? FX_LANE_HEIGHT + 4 : 0) +
                  (doc.fx?.music ? MUSIC_LANE_HEIGHT + 4 : 0)
                }px`,
              } as React.CSSProperties
            }
          >
            <Timeline
              collapsed={timelineCollapsed}
              onCollapse={toggleTimeline}
              pause={pausePreview}
              doc={doc}
              asset={asset}
              endpoint={endpoint}
              currentTime={time}
              onTextDraft={setTimelineTextDraft}
              index={index}
              select={setSegmentIndex}
              seek={seek}
              update={editor.update}
              brollId={brollId}
              selectBroll={selectBroll}
              split={split}
              cut={cut}
              mark={mark}
              toggleMark={toggleMark}
              addBroll={addBrollTab}
              fxCueId={fxCueId}
              selectFxCue={selectFxCue}
              openFxCue={openFxCue}
            />
          </div>
        )}
      </div>
      {doc && asset && (
        <ExportPanel
          open={exportOpen}
          setOpen={setExportOpen}
          taskId={taskId}
          clip={clip}
          doc={doc}
          asset={asset}
          save={editor.save}
        />
      )}
      <Dialog open={helpOpen} onOpenChange={setHelpOpen}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("workspace.shortcuts")}</DialogTitle>
            <DialogDescription>
              {t("workspace.shortcutsDescription")}
            </DialogDescription>
          </DialogHeader>
          <dl className="divide-y rounded-lg border">
            {SHORTCUTS.map(([keys, label]) => (
              <div
                key={label}
                className="flex items-center justify-between gap-3 px-3 py-2 text-sm"
              >
                <dt>{t(label)}</dt>
                <dd>
                  <Keys keys={keys.map(shortcutKey)} />
                </dd>
              </div>
            ))}
          </dl>
        </DialogContent>
      </Dialog>
      <RebuildDialog
        open={rebuildOpen}
        onOpenChange={setRebuildOpen}
        onRebuild={async () => {
          await editor.rebuild();
          setSegmentIndex(0);
          seek(0);
        }}
      />
      <BrowserBackupsDialog open={backupsOpen} onOpenChange={setBackupsOpen} onCleared={editor.recache} />
      <FeatureTourHost
        enabled={Boolean(doc && asset?.status === "ready")}
        pathname={tourPathname}
        navigate={tourNavigate}
        canStart
        busy={
          !doc ||
          asset?.status !== "ready" ||
          exportOpen ||
          helpOpen ||
          restoreOpen ||
          reloadOpen ||
          rebuildOpen ||
          versionsOpen ||
          backupsOpen ||
          !!leaveTarget ||
          combining
        }
        onInspectorTab={openInspectorTab}
      />
      {versionsOpen && asset && <VersionHistory endpoint={endpoint} asset={asset}
        onClose={() => setVersionsOpen(false)}
        restore={snapshot => {
          editor.restore(snapshot);
          setBrollId(null);
          jump(0, snapshot);
          toast.success(t("versions.restored"));
        }} />}
      <Dialog open={restoreOpen} onOpenChange={setRestoreOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("workspace.restoreTitle")}</DialogTitle>
            <DialogDescription>
              {t("workspace.restoreDescription")}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRestoreOpen(false)}>
              {t("workspace.keepEditing")}
            </Button>
            <Button
              onClick={() => {
                if (asset) editor.restore(structuredClone(asset.original));
                setSegmentIndex(0);
                seek(0);
                setRestoreOpen(false);
              }}
            >
              {t("workspace.restore")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={reloadOpen} onOpenChange={setReloadOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("workspace.reloadTitle")}</DialogTitle>
            <DialogDescription>
              {t("workspace.reloadDescription")}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setReloadOpen(false)}>
              {t("workspace.keepLocalDraft")}
            </Button>
            <Button
              onClick={async () => {
                try {
                  await editor.reload();
                  setReloadOpen(false);
                } catch (e) {
                  toast.error(editorMessage(t, (e as Error).message));
                }
              }}
            >
              {t("workspace.loadSaved")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
