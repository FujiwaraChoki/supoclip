"use client";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import {
  AlertIcon, ArrowLeftIcon, CheckIcon, ChevronDownIcon, CloudOffIcon, DownloadIcon, DriveIcon, HistoryIcon,
  KeyboardIcon, LayersIcon, LibraryIcon, LoadingIcon, MoreIcon, RedoIcon, RefreshIcon, RestartIcon, SaveIcon,
  UndoIcon,
} from "@/components/icons";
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
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { downloadBlob } from "@/lib/clip-actions";
import {
  clamp,
  editDuration,
  locate,
  manualFraming,
  outputTime,
  remapCaptionTransforms,
  trimSegment,
  splitSegment,
  timecode,
  type CaptionStyle,
  type EditDocument,
} from "@/lib/editor/document";
import { DEFAULT_EDIT_STYLE, isFxTemplate } from "@/lib/fx/core/types";
import type { LogoPlacement } from "@/lib/brand-logo";
import { cn } from "@/lib/utils";
import type { TextDraft } from "@/lib/editor/render";
import { editorRequest, useEditor } from "./use-editor";
import { Preview } from "./preview";
import { Timeline } from "./timeline";
import { Inspector, type InspectorTab } from "./inspector";
import { ExportPanel, readyEditor, type ClipSummary } from "./export-panel";
import { partTitle } from "@/components/app/clip-wall";
import { AIPrompt } from "./ai-prompt";
import {
  AnimatedGraphicsNotice,
  BrowserBackupsDialog,
  RebuildDialog,
  SourceIncompleteAlert,
  downloadPreviousDraft,
} from "./editor-recovery";
import { draftCacheKey, pruneDrafts, removeDraft } from "@/lib/editor/draft-cache";
import { createPreviewFxAudio } from "@/lib/fx/audio-preview";
import { usePathname, useRouter } from "next/navigation";
import { taskDetailKeys } from "@/lib/queries/task-detail";
import { FeatureTourHost } from "@/components/feature-tour";
import { FX_LANE_HEIGHT, removeFxCue } from "./fx-track";
import { MUSIC_LANE_HEIGHT } from "./music-track";
import { editorMessage, editorStatus, Keys, Panel, ToolButton } from "./studio-ui";

const INSPECTOR_TABS: readonly InspectorTab[] = ["captions", "framing", "broll", "audio", "effects", "edits"];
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

interface Props {
  taskId: string;
  title: string;
  clips: ClipSummary[];
  clip: ClipSummary;
  onSelect: (id: string) => void;
  refreshClips: (id?: string) => Promise<void>;
}
export function EditorWorkspace({
  taskId,
  title,
  clips,
  clip,
  onSelect,
  refreshClips,
}: Props) {
  // The studio hosts its own tour: it never leaves this page, so there is nowhere to navigate to.
  const tourPathname = usePathname() ?? "";
  const router = useRouter();
  const queryClient = useContext(QueryClientContext);
  const tourNavigate = useCallback(() => {}, []);
  const t = useTranslations("editor");
  const tHome = useTranslations("home");
  const endpoint = `/api/tasks/${taskId}/clips/${clip.id}/editor`;
  const editor = useEditor(endpoint),
    doc = editor.document,
    asset = editor.asset,
    graphicsNotice = asset?.animatedGraphics === true && asset.appliedRevision == null;
  const [tab, setTab] = useState<InspectorTab>("captions"),
    [segmentIndex, setSegmentIndex] = useState(0),
    [sourceTime, setTime] = useState(0);
  // Paint timeline typing immediately without adding a history/save entry per key.
  const [timelineTextDraft, setTimelineTextDraft] = useState<TextDraft>();
  const [seekRequest, setSeekRequest] = useState({ time: 0, nonce: 0 });
  const [mark, setMark] = useState<number | null>(null);
  useEffect(() => setMark(null), [doc?.segments]);
  const [exportOpen, setExportOpen] = useState(false),
    [helpOpen, setHelpOpen] = useState(false),
    [restoreOpen, setRestoreOpen] = useState(false),
    [reloadOpen, setReloadOpen] = useState(false),
    [rebuildOpen, setRebuildOpen] = useState(false),
    [backupsOpen, setBackupsOpen] = useState(false),
    [leaveOpen, setLeaveOpen] = useState(false);
  const [savingClip, setSavingClip] = useState<{ progress: number } | null>(null);
  const backWarnedRef = useRef(false);
  const saveClipControlRef = useRef<AbortController | null>(null);
  const combineControlRef = useRef<AbortController | null>(null);
  const applyAllControlRef = useRef<AbortController | null>(null);
  const pauseRef = useRef<(() => void) | null>(null);
  const initializedTimeRef = useRef<string | null>(null);
  // Older releases kept every opened clip's full undo history in this
  // browser. Shrink those copies; unsaved changes always stay.
  useEffect(() => {
    pruneDrafts({ keep: draftCacheKey(endpoint) });
  }, [endpoint]);
  useEffect(() => () => {
    saveClipControlRef.current?.abort();
    combineControlRef.current?.abort();
    applyAllControlRef.current?.abort();
  }, []);
  const [selected, setSelected] = useState<string[]>([]),
    [combining, setCombining] = useState(false);
  const [brollId, setBrollId] = useState<string | null>(null);
  // The dynamic-edit cue selected on the FX lane (stored id); forgotten once the cue is gone (deleted, re-planned).
  const [selectedCue, setSelectedCue] = useState<string | null>(null);
  const fxCueId = selectedCue && doc?.fx?.cues.some((cue) => cue.id === selectedCue) ? selectedCue : null;
  const [clipsOpen, setClipsOpen] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const index = doc ? Math.min(segmentIndex, Math.max(0, doc.segments.length - 1)) : 0;
  // "Analyse face" finished: pick up the new face track and matte so the preview draws them (the draft is kept).
  const { refreshAsset, adoptBasis } = editor;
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
  // Reset back-button warning whenever the draft becomes saved or changes.
  useEffect(() => {
    backWarnedRef.current = false;
  }, [doc, editor.status]);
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
      setSelectedCue(null);
      setTab("broll");
    }
  }, []);
  const selectFxCue = useCallback((id: string | null) => {
    setSelectedCue(id);
    if (id) setBrollId(null);
  }, []);
  const openFxCue = useCallback((id: string) => {
    setSelectedCue(id);
    setTab("edits");
  }, []);
  const openInspectorTab = useCallback((id: string) => {
    if (isInspectorTab(id)) setTab(id);
  }, []);
  const handleClipApplied = useCallback(
    async (appliedClipId: string, filename: string, appliedRevision?: number | null) => {
      if (appliedClipId === clip.id) {
        adoptBasis(filename, appliedRevision);
      }
      void queryClient?.invalidateQueries({ queryKey: taskDetailKeys.detail(taskId) });
      try {
        await refreshClips();
      } catch {
        /* Task clip list refreshes next time the page loads too. */
      }
    },
    [adoptBasis, clip.id, queryClient, refreshClips, taskId],
  );
  const leave = () => {
    void queryClient?.invalidateQueries({ queryKey: taskDetailKeys.detail(taskId) });
    router.push(`/tasks/${taskId}`);
  };
  const handleBack = async () => {
    try {
      await editor.save();
    } catch {
      if (!backWarnedRef.current) {
        backWarnedRef.current = true;
        toast.error(t("workspace.saveBeforeLeave"));
        return;
      }
    }
    // The draft is safe, but the clip on the results page is still the old render: say so before leaving.
    // Only after editing in this visit (something to undo): an older draft that was left as a draft on
    // purpose is not asked about every time the studio is opened.
    if (editor.hasUnappliedEdits && editor.canUndo && !editor.error) {
      setLeaveOpen(true);
      return;
    }
    leave();
  };
  const saveToClip = async (): Promise<boolean> => {
    if (!doc || !asset || savingClip) return false;
    saveClipControlRef.current?.abort();
    const control = new AbortController();
    saveClipControlRef.current = control;
    setSavingClip({ progress: 0 });
    try {
      await editor.save();
      control.signal.throwIfAborted();
      const startedJob = await editorRequest<{ id: string }>(
        `${endpoint}/exports`,
        "POST",
        {
          basis: asset.basis,
          preset: "tiktok",
          document: doc,
          apply_to_clip: true,
        },
        control.signal,
      );
      const startedAt = Date.now();
      for (;;) {
        control.signal.throwIfAborted();
        const job = await editorRequest<{
          status: string;
          progress?: number;
          filename?: string;
          applied?: boolean;
          applied_revision?: number | null;
          error?: string;
        }>(
          `${endpoint}/exports/${startedJob.id}`,
          "GET",
          undefined,
          control.signal,
        );
        if (job.status === "failed" || job.status === "cancelled") {
          throw new Error(job.error || "Export failed");
        }
        if (job.status === "completed") {
          if (job.filename) {
            await handleClipApplied(clip.id, job.filename, job.applied_revision ?? null);
          } else {
            // Fallback: queue apply if the worker completed before applying.
            const applyResp = await editorRequest<{
              id?: string;
              applied?: boolean;
              filename?: string;
              applied_revision?: number | null;
            }>(
              `${endpoint}/exports/${startedJob.id}/apply`,
              "POST",
              undefined,
              control.signal,
            );
            let appliedFilename = applyResp.filename;
            let appliedRevision = applyResp.applied_revision ?? null;
            if (!applyResp.applied && applyResp.id) {
              for (;;) {
                control.signal.throwIfAborted();
                const status = await editorRequest<{
                  status: string;
                  filename?: string;
                  applied_revision?: number | null;
                  error?: string;
                }>(`${endpoint}/exports/${applyResp.id}`, "GET", undefined, control.signal);
                if (status.status === "failed" || status.status === "cancelled") {
                  throw new Error(status.error || "Export failed");
                }
                if (status.status === "completed") {
                  appliedFilename = status.filename;
                  appliedRevision = status.applied_revision ?? null;
                  break;
                }
                await abortableDelay(1500, control.signal);
              }
            }
            if (appliedFilename) {
              await handleClipApplied(clip.id, appliedFilename, appliedRevision);
            }
          }
          toast.success(t("workspace.clipSaved"));
          return true;
        }
        if (typeof job.progress === "number") {
          setSavingClip({ progress: job.progress });
        }
        if (Date.now() - startedAt > 600_000) {
          throw new Error("Export failed");
        }
        await abortableDelay(1500, control.signal);
      }
    } catch (e) {
      if (!control.signal.aborted) {
        toast.error(editorMessage(t, (e as Error).message));
      }
      return false;
    } finally {
      if (saveClipControlRef.current === control) {
        saveClipControlRef.current = null;
        setSavingClip(null);
      }
    }
  };
  // Dragging the generated layout does nothing: offer the way to take the framing over.
  const reframeByHand = useCallback(() => {
    updateEditor((current) => ({ ...current, framing: manualFraming(current.framing) }));
    toast.dismiss("reframe-blocked");
  }, [updateEditor]);
  const explainBlockedReframe = useCallback((generated: boolean) => {
    toast(t(generated ? "framing.blockedGenerated" : "framing.blocked"), {
      id: "reframe-blocked",
      ...(generated ? { action: { label: t("framing.reframe"), onClick: reframeByHand } } : {}),
    });
  }, [reframeByHand, t]);
  const switchClip = async (id: string) => {
    if (id === clip.id || combining) return;
    try {
      await editor.save();
    } catch {
      toast.error(t("workspace.keepLocal"));
      return;
    }
    onSelect(id);
  };
  /** Changes the drafts of the project's other clips; `change` gets each clip's draft and its endpoint. */
  const changeOthers = useCallback(async (
    change: (document: EditDocument, url: string, signal: AbortSignal) => EditDocument | Promise<EditDocument>,
    done: string,
  ) => {
    applyAllControlRef.current?.abort();
    const control = new AbortController();
    applyAllControlRef.current = control;
    try {
      await saveEditor();
      control.signal.throwIfAborted();
      for (const c of clips) {
        if (c.id === clip.id) continue;
        control.signal.throwIfAborted();
        const url = `/api/tasks/${taskId}/clips/${c.id}/editor`;
        const state = await readyEditor(url, control.signal);
        control.signal.throwIfAborted();
        const document = await change(state.draft.document, url, control.signal);
        await editorRequest(
          url,
          "PATCH",
          { basis: state.basis, revision: state.draft.revision, document },
          control.signal,
        );
        // Drop any stale browser cache for the updated clip so opening it loads the change.
        removeDraft(draftCacheKey(url));
      }
      if (!control.signal.aborted) toast.success(done);
    } catch (e) {
      if (!control.signal.aborted) toast.error(editorMessage(t, (e as Error).message));
    } finally {
      if (applyAllControlRef.current === control) applyAllControlRef.current = null;
    }
  }, [clip.id, clips, saveEditor, t, taskId]);
  const applyAll = useCallback((style: CaptionStyle) => changeOthers(async (baseDoc, url, signal) => {
    const nextDoc: EditDocument = remapCaptionTransforms(baseDoc, { ...baseDoc, captions: style });
    // Resolve FX caption templates on the server when applying an animated template to another clip.
    if (!isFxTemplate(style.template) && !nextDoc.fx) return nextDoc;
    try {
      const resolved = await editorRequest<{ document: EditDocument }>(
        `${url}/fx/resolve`,
        "POST",
        { document: nextDoc, style: nextDoc.fx?.style ?? DEFAULT_EDIT_STYLE },
        signal,
      );
      return resolved.document;
    } catch {
      if (signal.aborted) throw signal.reason;
      /* Fall back to saving the caption style directly when FX isn't planned or enabled on that clip. */
      return nextDoc;
    }
  }, t("workspace.styleApplied")), [changeOthers, t]);
  const applyLogoToAll = useCallback(
    (logo: LogoPlacement) => changeOthers((document) => ({ ...document, logo }), tHome("logo.appliedToAll")),
    [changeOthers, tHome],
  );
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
    leaveOpen,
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
    leaveOpen,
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
        s.helpOpen ||
        s.exportOpen ||
        s.restoreOpen ||
        s.reloadOpen ||
        s.rebuildOpen ||
        s.backupsOpen ||
        s.leaveOpen ||
        Boolean(target.closest("[role=dialog]"));
      if (modalOpen || !currentDoc || !currentAsset) return;
      if (event.metaKey || event.ctrlKey) {
        if (key === "s") {
          event.preventDefault();
          void saveEditor().catch(() => {});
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
        const at = videoRef.current?.currentTime ?? timeRef.current;
        updateEditor(d => trimSegment(d, segment.id, key === "i" ? "start" : "end", at, currentAsset.duration));
      }
      if (key === "s") {
        event.preventDefault();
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
  }, [navigate, redoEditor, saveEditor, split, toggleMark, undoEditor, updateEditor]);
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
    // data-editor-studio hides the app's floating feedback button, which would cover the timeline.
    <div data-editor-studio="" className="flex min-h-dvh flex-col bg-stone-100 lg:h-dvh lg:overflow-hidden dark:bg-stone-950">
      <header className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 lg:h-14 lg:flex-nowrap lg:py-0">
        <Button
          variant="ghost"
          size="icon"
          className="rounded-full"
          aria-label={t("editPage.back")}
          onClick={() => void handleBack()}
        >
          <ArrowLeftIcon />
        </Button>
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <h1 className="min-w-0 truncate text-sm font-semibold">{title}</h1>
          <span aria-hidden className="text-muted-foreground">/</span>
          <Popover open={clipsOpen} onOpenChange={setClipsOpen}>
            <PopoverTrigger asChild>
              <Button variant="ghost" size="sm" className="h-8 shrink-0 gap-1.5 rounded-full bg-background px-3 shadow-[0_1px_2px_rgb(0_0_0/0.05)] ring-1 ring-black/[0.06] hover:bg-background/80 dark:ring-white/10" aria-label={t("workspace.switchClip")}>
                <span
                  aria-hidden
                  className="h-5 w-3 shrink-0 rounded-[2px] bg-muted"
                  style={{
                    backgroundImage: `url(${endpoint}/media/thumbnails.jpg${asset?.mediaVersion ? `?v=${encodeURIComponent(asset.mediaVersion)}` : ""})`,
                    backgroundSize: "auto 100%",
                  }}
                />
                <span className="max-w-48 truncate">{clipPickerLabel(t, clip)}</span>
                <span className="text-muted-foreground tabular-nums">
                  {t("workspace.clipOf", { count: clips.length })}
                </span>
                <ChevronDownIcon className="opacity-60" />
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
                      <span
                        aria-hidden
                        className="h-10 w-6 shrink-0 rounded-[3px] bg-muted"
                        style={{
                          backgroundImage: `url(/api/tasks/${taskId}/clips/${c.id}/editor/media/thumbnails.jpg)`,
                          backgroundSize: "auto 100%",
                        }}
                      />
                      <button
                        disabled={combining}
                        className="min-w-0 flex-1 text-left outline-none after:absolute after:inset-0 after:rounded-md focus-visible:after:ring-[3px] focus-visible:after:ring-ring/50 disabled:pointer-events-none disabled:opacity-50"
                        onClick={() => {
                          setClipsOpen(false);
                          void switchClip(c.id);
                        }}
                        aria-pressed={current}
                        aria-label={t("workspace.editClip", { order: c.clip_order })}
                      >
                        <span className="flex items-center justify-between gap-2 text-xs">
                          <span className="min-w-0 truncate font-medium">{clipPickerLabel(t, c)}</span>
                          <span className="text-muted-foreground tabular-nums">{timecode(c.duration)}</span>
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
                    {combining ? <LoadingIcon className="animate-spin" /> : <LayersIcon />}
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
        </div>
        <span
          role="status"
          aria-live="polite"
          className={cn(
            "flex items-center gap-1.5 text-xs text-muted-foreground",
            editor.error && "text-destructive",
          )}
        >
          {saved ? (
            <CheckIcon className="size-3.5" />
          ) : saving ? (
            <LoadingIcon className="size-3.5 animate-spin" />
          ) : editor.error ? (
            <CloudOffIcon className="size-3.5" />
          ) : null}
          <span className="max-sm:sr-only">
            {editorStatus(t, editor.status)}
            {/* "All changes saved" alone reads as "my clip is updated": the draft is saved, the clip is not. */}
            {saved && editor.hasUnappliedEdits && <> · {t("status.notInClip")}</>}
          </span>
        </span>
        <div className="flex items-center">
          <ToolButton
            label={t("workspace.undo")}
            shortcut={[t("keys.mod"), "Z"]}
            disabled={!editor.canUndo}
            onClick={editor.undo}
          >
            <UndoIcon />
          </ToolButton>
          <ToolButton
            label={t("workspace.redo")}
            shortcut={[t("keys.mod"), t("keys.shift"), "Z"]}
            disabled={!editor.canRedo}
            onClick={editor.redo}
          >
            <RedoIcon />
          </ToolButton>
          <ToolButton
            label={t("workspace.shortcuts")}
            shortcut="?"
            onClick={() => setHelpOpen(true)}
          >
            <KeyboardIcon />
          </ToolButton>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label={t("workspace.more")}>
                <MoreIcon />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              <DropdownMenuItem disabled={!doc} onSelect={() => setRestoreOpen(true)}>
                <RestartIcon />
                {t("workspace.restore")}
              </DropdownMenuItem>
              <DropdownMenuItem
                disabled={asset?.status !== "ready"}
                onSelect={() => setRebuildOpen(true)}
              >
                <RefreshIcon />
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
                  <HistoryIcon />
                  {t("recovery.downloadPrevious")}
                </DropdownMenuItem>
              )}
              <DropdownMenuItem onSelect={() => setBackupsOpen(true)}>
                <DriveIcon />
                {t("recovery.browserBackups")}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <p className="px-2 py-1.5 text-xs text-muted-foreground">{t("workspace.draftNote")}</p>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <div className="flex items-center gap-2">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                data-tour="studio-save-clip"
                className="rounded-full px-4"
                variant={editor.hasUnappliedEdits ? "default" : "outline"}
                disabled={!doc || Boolean(savingClip) || Boolean(editor.error)}
                onClick={() => void saveToClip()}
              >
                {savingClip ? (
                  <LoadingIcon className="animate-spin" />
                ) : !editor.hasUnappliedEdits ? (
                  <CheckIcon />
                ) : (
                  <SaveIcon />
                )}
                {savingClip
                  ? savingClip.progress > 0
                    ? t("workspace.savingClipProgress", { progress: savingClip.progress })
                    : t("workspace.savingClip")
                  : editor.hasUnappliedEdits
                    ? t("workspace.saveClip")
                    : t("workspace.clipUpToDate")}
              </Button>
            </TooltipTrigger>
            <TooltipContent className="max-w-64">
              {t(editor.hasUnappliedEdits ? "workspace.saveClipHint" : "workspace.clipUpToDateHint")}
            </TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                className="rounded-full px-4"
                variant={editor.hasUnappliedEdits ? "outline" : "default"}
                disabled={!doc || Boolean(savingClip)}
                onClick={() => setExportOpen(true)}
              >
                <DownloadIcon />
                {t("workspace.export")}
              </Button>
            </TooltipTrigger>
            <TooltipContent className="max-w-64">{t("workspace.exportHint")}</TooltipContent>
          </Tooltip>
        </div>
      </header>
      {(editor.error || editor.storageError || asset?.sourceIncomplete || graphicsNotice) && (
        <div className="shrink-0 space-y-2 border-b px-3 py-2 sm:px-4">
          {graphicsNotice && !editor.error && <AnimatedGraphicsNotice />}
          {asset?.sourceIncomplete && !editor.error && (
            <SourceIncompleteAlert
              duration={asset.sourceIncomplete.duration}
              expected={asset.sourceIncomplete.expected}
              onRebuild={() => setRebuildOpen(true)}
            />
          )}
          {editor.error && (
            <Alert variant="destructive" className="border-0 bg-destructive/5 py-2">
              <AlertIcon />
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
              <AlertIcon />
              <AlertDescription className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <span className="mr-auto">{t("workspace.storageFull")}</span>
                <Button size="sm" variant="outline" onClick={() => setBackupsOpen(true)}>
                  <DriveIcon />
                  {t("recovery.manageBackups")}
                </Button>
              </AlertDescription>
            </Alert>
          )}
        </div>
      )}
      <div className="flex flex-1 flex-col gap-2 px-2 lg:min-h-0 lg:flex-row">
        {doc && asset?.status === "ready" ? (
          <>
            <main className="flex min-w-0 flex-col lg:min-h-0 lg:flex-1">
              <Preview
                doc={doc}
                asset={asset}
                endpoint={endpoint}
                taskId={taskId}
                segmentIndex={index}
                select={setSegmentIndex}
                time={time}
                onTime={setTime}
                seekRequest={seekRequest}
                navigate={navigate}
                textDraft={timelineTextDraft}
                tab={tab}
                update={editor.update}
                videoRef={videoRef}
                pauseRef={pauseRef}
                fxAudio={createPreviewFxAudio}
                footer={previewFooter}
                onReframeBlocked={explainBlockedReframe}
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
                seek={seekSource}
                update={updateEditor}
                applyAll={applyAll}
                applyLogoToAll={clips.length > 1 ? applyLogoToAll : undefined}
                taskId={taskId}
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
                <AlertIcon className="size-6 text-destructive" />
              ) : (
                <LibraryIcon large className="size-6 text-muted-foreground" />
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
              <LoadingIcon className="mt-5 size-5 animate-spin text-muted-foreground" />
            )}
          </Panel>
        )}
      </div>
      {doc && asset?.status === "ready" && (
        // Grows by the FX and music lanes (plus their 4 px gaps) when the draft has them.
        <div
          className="shrink-0 p-2 lg:h-[var(--studio-timeline-height)]"
          style={
            {
              "--studio-timeline-height": `${
                252 +
                (doc.hookTitle?.trim() ? 32 : 0) +
                (doc.fx ? FX_LANE_HEIGHT + 4 : 0) +
                (doc.fx?.music ? MUSIC_LANE_HEIGHT + 4 : 0)
              }px`,
            } as React.CSSProperties
          }
        >
          <Timeline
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
            mark={mark}
            toggleMark={toggleMark}
            addBroll={addBrollTab}
            fxCueId={fxCueId}
            selectFxCue={selectFxCue}
            openFxCue={openFxCue}
          />
        </div>
      )}
      {doc && asset && (
        <ExportPanel
          open={exportOpen}
          setOpen={setExportOpen}
          taskId={taskId}
          clip={clip}
          clips={clips}
          doc={doc}
          asset={asset}
          save={editor.save}
          onClipApplied={handleClipApplied}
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
          <dl className="rounded-xl bg-muted">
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
          backupsOpen ||
          leaveOpen ||
          combining
        }
        onInspectorTab={openInspectorTab}
      />
      <Dialog open={leaveOpen} onOpenChange={(open) => { if (!savingClip) setLeaveOpen(open); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("workspace.leaveTitle")}</DialogTitle>
            <DialogDescription>{t("workspace.leaveDescription")}</DialogDescription>
          </DialogHeader>
          {/* Three choices with long labels in some languages: stacked, full width, free to wrap. */}
          <DialogFooter className="flex-col gap-2 sm:flex-col sm:justify-start">
            <Button
              className="h-auto min-h-9 w-full whitespace-normal py-2"
              disabled={Boolean(savingClip)}
              onClick={async () => {
                if (await saveToClip()) {
                  setLeaveOpen(false);
                  leave();
                }
              }}
            >
              {savingClip ? <LoadingIcon className="animate-spin" /> : <SaveIcon />}
              {savingClip
                ? savingClip.progress > 0
                  ? t("workspace.savingClipProgress", { progress: savingClip.progress })
                  : t("workspace.savingClip")
                : t("workspace.saveClipAndLeave")}
            </Button>
            <Button
              variant="outline"
              className="h-auto min-h-9 w-full whitespace-normal py-2"
              disabled={Boolean(savingClip)}
              onClick={() => {
                setLeaveOpen(false);
                leave();
              }}
            >
              {t("workspace.leaveWithDraft")}
            </Button>
            <Button
              variant="ghost"
              className="h-auto min-h-9 w-full whitespace-normal py-2"
              disabled={Boolean(savingClip)}
              onClick={() => setLeaveOpen(false)}
            >
              {t("workspace.keepEditing")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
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
                if (asset) editor.update(() => structuredClone(asset.original));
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
