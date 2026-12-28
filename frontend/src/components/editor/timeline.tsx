"use client";
import {
  ArrowLeftIcon, ArrowRightIcon, AudioIcon, CaptionsIcon, CaptionsOffIcon, ClapperIcon, ClipIcon, CloseIcon,
  CopyIcon, CropIcon, FlagIcon, LibraryIcon, MusicIcon, MuteIcon, SparklesIcon, TextIcon, TrashIcon, VolumeIcon,
  ZoomInIcon, ZoomOutIcon,
} from "@/components/icons";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { useTranslations } from "next-intl";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import {
  beyondFootage,
  canSplitSegment,
  captionGroups,
  clamp,
  editDuration,
  finalDuration,
  hookRange,
  locate,
  mappedBroll,
  mappedWords,
  outputTime,
  placeBrollOnTimeline,
  replaceCaptionGroup,
  sequence,
  MAX_SEGMENTS,
  MIN_SEGMENT,
  trimSegment,
  timecode,
  uid,
  type EditDocument,
  type EditorState,
} from "@/lib/editor/document";
import { editRange, markedRange } from "@/lib/editor/range";
import { Panel, ToolButton } from "./studio-ui";
import { Filmstrip } from "./filmstrip";
import { InlineText } from "./inline-text";
import { HookTrack } from "./hook-track";
import { FxTrack } from "./fx-track";
import { MusicTrack } from "./music-track";
import { prepareTextDraft, type TextDraft } from "@/lib/editor/render";
import { joinWords } from "@/lib/fx/core/spacing";

interface Props {
  doc: EditDocument;
  asset: EditorState;
  endpoint: string;
  /** Playhead on the source timeline (the video element's time). */
  currentTime: number;
  onTextDraft: (draft: TextDraft | undefined) => void;
  index: number;
  select: (index: number) => void;
  pause: () => void;
  seek: (time: number) => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  brollId: string | null;
  selectBroll: (id: string | null) => void;
  /** Open the B-roll panel to add footage. */
  addBroll?: (time: number) => void;
  split: () => void;
  mark: number | null;
  toggleMark: () => void;
  /** Selected dynamic-edit cue (stored id) shared with the inspector. */
  fxCueId?: string | null;
  selectFxCue?: (id: string | null) => void;
  /** Open a cue in the inspector's Edits tab. */
  openFxCue?: (id: string) => void;
}

const TRACK = {
  video: "h-12 [@media(max-height:780px)]:h-10",
  broll: "h-8",
  captions: "h-7",
  hook: "h-7",
  audio: "h-8",
  fx: "h-10",
  music: "h-5",
};

/** Ruler label: whole seconds as m:ss, half seconds with one decimal. */
function rulerLabel(seconds: number, step: number) {
  const minutes = Math.floor(seconds / 60),
    rest = seconds - minutes * 60;
  return `${minutes}:${step < 1 ? rest.toFixed(1).padStart(4, "0") : String(Math.round(rest)).padStart(2, "0")}`;
}

/** A readable ruler step for the visible duration. */
function rulerStep(visibleSeconds: number, width: number) {
  const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120];
  const labels = clamp(Math.floor(width / 64), 1, 10);
  return steps.find((step) => visibleSeconds / step <= labels) ?? Math.ceil(visibleSeconds / labels / 60) * 60;
}

/** Build a single SVG path for all waveform bars in a segment (1 DOM node instead of hundreds of <rect>s). */
function buildWaveformPath(waveform: number[], from: number, to: number): string {
  const parts: string[] = [];
  for (let i = from; i < to; i++) {
    const v = waveform[i];
    const h = Math.max(2, v * 36);
    const y = 20 - h / 2;
    const x = i - from + 0.15;
    parts.push(`M${x.toFixed(2)} ${y.toFixed(2)}h0.7v${h.toFixed(2)}h-0.7Z`);
  }
  return parts.join("");
}

type ScrubHandlers = {
  onPointerDown: (e: React.PointerEvent) => void;
  onPointerMove: (e: React.PointerEvent) => void;
  onPointerUp: () => void;
  onPointerCancel: () => void;
  onLostPointerCapture: () => void;
};

const RulerLane = memo(function RulerLane({
  total,
  zoom,
  rulerWidth,
  scrubbing,
}: {
  total: number;
  zoom: number;
  rulerWidth: number;
  scrubbing: ScrubHandlers;
}) {
  const step = rulerStep(total / zoom, rulerWidth);
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;
  const ticks = useMemo(
    () =>
      Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step).filter(
        (tick) => tick === 0 || total - tick > step * 0.35,
      ),
    [total, step],
  );
  const minor = useMemo(
    () =>
      Array.from({ length: Math.ceil(total / (step / 4)) }, (_, i) => (i * step) / 4).filter(
        (time) => Math.abs(time / step - Math.round(time / step)) > 1e-6,
      ),
    [total, step],
  );
  return (
    <div className="relative h-7 cursor-ew-resize touch-none select-none" {...scrubbing}>
      {ticks.map((tick) => (
        <span
          key={tick}
          className="pointer-events-none absolute top-1 -translate-x-1/2 font-mono text-[10px] text-muted-foreground tabular-nums first:translate-x-0"
          style={{ left: pct(tick) }}
        >
          {rulerLabel(tick, step)}
        </span>
      ))}
      {minor.map((time) => (
        <span
          key={time}
          aria-hidden
          className="pointer-events-none absolute top-[11px] size-[3px] -translate-x-1/2 rounded-full bg-stone-300 dark:bg-stone-700"
          style={{ left: pct(time) }}
        />
      ))}
    </div>
  );
});

const VideoLane = memo(function VideoLane({
  items,
  total,
  index,
  hasRange,
  thumbnailUrl,
  duration,
  scrubbing,
  pause,
  seekOut,
  at,
  select,
  seek,
  beginTrim,
  moveTrim,
  endTrim,
}: {
  items: ReturnType<typeof sequence>;
  total: number;
  index: number;
  hasRange: boolean;
  thumbnailUrl: string;
  duration: number;
  scrubbing: ScrubHandlers;
  pause: () => void;
  seekOut: (time: number) => void;
  at: (clientX: number) => number;
  select: (index: number) => void;
  seek: (time: number) => void;
  beginTrim: (e: React.PointerEvent, segmentIndex: number, edge: "start" | "end") => void;
  moveTrim: (e: React.PointerEvent) => void;
  endTrim: () => void;
}) {
  const t = useTranslations("editor");
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;
  return (
    <div className={cn("relative", TRACK.video)} {...scrubbing}>
      {items.map((item) => {
        const length = item.end - item.start;
        const selected = item.index === index;
        return (
          <div
            key={item.segment.id}
            role="button"
            tabIndex={0}
            aria-pressed={selected}
            aria-label={`${t("timeline.segment", { n: item.index + 1 })}, ${timecode(item.segment.start)} – ${timecode(item.segment.end)}`}
            className={cn(
              "absolute inset-y-0 overflow-hidden rounded-lg bg-stone-300 outline-none focus-visible:ring-2 focus-visible:ring-ring dark:bg-stone-700",
              selected && "ring-2 ring-foreground",
            )}
            style={{
              left: pct(item.start),
              width: pct(length),
            }}
            onPointerDown={(e) => {
              e.stopPropagation();
              pause();
              seekOut(at(e.clientX));
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                select(item.index);
                seek(item.segment.start);
              }
            }}
          >
            <Filmstrip url={thumbnailUrl} start={item.segment.start} end={item.segment.end} duration={duration} />
            <span className="pointer-events-none absolute bottom-1 left-2.5 max-w-[calc(100%-1.25rem)] truncate rounded bg-black/55 px-1.5 py-px text-[10px] font-medium text-white backdrop-blur-sm">
              {t("timeline.segment", { n: item.index + 1 })}
            </span>
            {!hasRange && (["start", "end"] as const).map((edge) => (
              <span
                key={edge}
                aria-hidden
                className={cn(
                  "group/handle absolute inset-y-0 z-10 flex w-2.5 cursor-ew-resize touch-none items-center justify-center opacity-0 transition-opacity hover:opacity-100",
                  edge === "start" ? "left-0 rounded-l-lg" : "right-0 rounded-r-lg",
                  "bg-foreground",
                  selected && "opacity-100",
                )}
                onPointerDown={(e) => beginTrim(e, item.index, edge)}
                onPointerMove={moveTrim}
                onPointerUp={endTrim}
                onPointerCancel={endTrim}
                onLostPointerCapture={endTrim}
              >
                <span className="h-4 w-0.5 rounded-full bg-background/80" />
              </span>
            ))}
          </div>
        );
      })}
    </div>
  );
});

const CaptionGroupPill = memo(function CaptionGroupPill({
  label,
  left,
  width,
  start,
  wordIdsKey,
  trackLabel,
  onBeginGroup,
  onDraftGroup,
  onCommitGroup,
}: {
  label: string;
  left: string;
  width: string;
  start: number;
  wordIdsKey: string;
  trackLabel: string;
  onBeginGroup: (start: number) => void;
  onDraftGroup: (start: number, text: string | null) => void;
  onCommitGroup: (wordIdsKey: string, text: string) => void;
}) {
  const style = useMemo(() => ({ left, width }), [left, width]);
  const handleBegin = useCallback(() => onBeginGroup(start), [onBeginGroup, start]);
  const handleDraft = useCallback((text: string | null) => onDraftGroup(start, text), [onDraftGroup, start]);
  const handleCommit = useCallback((text: string) => onCommitGroup(wordIdsKey, text), [onCommitGroup, wordIdsKey]);
  return (
    <InlineText
      value={label}
      label={trackLabel}
      maxLength={960}
      className="absolute inset-y-0 overflow-hidden rounded-md bg-stone-100 px-1.5 text-left text-[11px] leading-7 text-stone-600 transition-colors hover:bg-stone-200 dark:bg-stone-800 dark:text-stone-300"
      style={style}
      title={label}
      onBegin={handleBegin}
      onDraft={handleDraft}
      onCommit={handleCommit}
    >
      <span className="block truncate">{label}</span>
    </InlineText>
  );
});

const CaptionLane = memo(function CaptionLane({
  doc,
  total,
  duration,
  scrubbing,
  pause,
  seekOut,
  onTextDraft,
  update,
}: {
  doc: EditDocument;
  total: number;
  duration: number;
  scrubbing: ScrubHandlers;
  pause: () => void;
  seekOut: (time: number) => void;
  onTextDraft: (draft: TextDraft | undefined) => void;
  update: Props["update"];
}) {
  const t = useTranslations("editor");
  const trackLabel = t("timeline.tracks.captions");
  const docRef = useRef(doc);
  docRef.current = doc;
  const durationRef = useRef(duration);
  durationRef.current = duration;
  const groups = captionGroups(mappedWords(doc), doc.captions.wordsPerLine);
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;

  const handleBeginGroup = useCallback((start: number) => {
    pause();
    seekOut(start + 0.001);
  }, [pause, seekOut]);
  const handleDraftGroup = useCallback((start: number, text: string | null) => {
    onTextDraft(text === null ? undefined : prepareTextDraft(docRef.current, start, "captions", text));
  }, [onTextDraft]);
  const handleCommitGroup = useCallback((wordIdsKey: string, text: string) => {
    const ids = wordIdsKey.split("\u0000");
    update((current) => replaceCaptionGroup(current, ids, text, durationRef.current));
  }, [update]);

  return (
    <div className={cn("relative", TRACK.captions, !doc.captions.enabled && "opacity-40")} {...scrubbing}>
      {groups.map((group) => {
        const label = joinWords(group.map((w) => w.text));
        const wordIdsKey = group.map((w) => w.id).join("\u0000");
        return (
          <CaptionGroupPill
            key={`${group[0].id}-${group[0].start}`}
            label={label}
            left={pct(group[0].start)}
            width={pct(Math.max(0.05, group[group.length - 1].end - group[0].start))}
            start={group[0].start}
            wordIdsKey={wordIdsKey}
            trackLabel={trackLabel}
            onBeginGroup={handleBeginGroup}
            onDraftGroup={handleDraftGroup}
            onCommitGroup={handleCommitGroup}
          />
        );
      })}
    </div>
  );
}, (prev, next) =>
  prev.doc.segments === next.doc.segments &&
  prev.doc.words === next.doc.words &&
  prev.doc.captions.wordsPerLine === next.doc.captions.wordsPerLine &&
  prev.doc.captions.enabled === next.doc.captions.enabled &&
  prev.total === next.total &&
  prev.duration === next.duration &&
  prev.scrubbing === next.scrubbing &&
  prev.pause === next.pause &&
  prev.seekOut === next.seekOut &&
  prev.onTextDraft === next.onTextDraft &&
  prev.update === next.update,
);

const WaveformLane = memo(function WaveformLane({
  items,
  total,
  hasAudio,
  waveform,
  duration,
  muted,
  scrubbing,
}: {
  items: ReturnType<typeof sequence>;
  total: number;
  hasAudio: boolean;
  waveform: number[];
  duration: number;
  muted: boolean;
  scrubbing: ScrubHandlers;
}) {
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;
  const paths = useMemo(() => {
    if (!hasAudio || !waveform.length) return [];
    const n = waveform.length;
    return items.map((item) => {
      const from = Math.floor((item.segment.start / duration) * n);
      const to = Math.max(from + 1, Math.min(n, Math.ceil((item.segment.end / duration) * n)));
      return {
        id: item.segment.id,
        left: pct(item.start),
        width: pct(item.end - item.start),
        count: Math.max(1, to - from),
        d: buildWaveformPath(waveform, from, to),
      };
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasAudio, waveform, items, duration, total]);

  return (
    <div className={cn("relative", TRACK.audio, muted && "opacity-40")} {...scrubbing}>
      {paths.map((bar) => (
        <svg
          key={bar.id}
          aria-hidden
          className="pointer-events-none absolute top-0 h-8 text-stone-300 dark:text-stone-600"
          style={{ left: bar.left, width: bar.width }}
          viewBox={`0 0 ${bar.count} 40`}
          preserveAspectRatio="none"
        >
          <path d={bar.d} fill="currentColor" />
        </svg>
      ))}
    </div>
  );
});

/**
 * Classic sequence timeline: the edit as clips laid end to end on V1, with
 * B-roll, caption and audio tracks underneath and one playhead through all of
 * them. Times here are edit (output) seconds; the document stores source seconds.
 */
export const Timeline = memo(function Timeline({
  doc,
  asset,
  endpoint,
  currentTime,
  onTextDraft,
  index,
  select,
  pause,
  seek,
  update,
  brollId,
  selectBroll,
  addBroll,
  fxCueId = null,
  selectFxCue,
  openFxCue,
  split,
  mark,
  toggleMark,
}: Props) {
  const t = useTranslations("editor");
  const [zoom, setZoom] = useState(1);
  const [soundPicker, setSoundPicker] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const lanes = useRef<HTMLDivElement>(null);
  const items = sequence(doc);
  const total = Math.max(0.01, editDuration(doc));
  // The finished clip's length: freezes and speed ramps change it (lanes stay on the edit timeline).
  const final = doc.fx ? finalDuration(doc) : total;
  const warped = Math.abs(final - total) > 1e-6;
  const showFx = !!doc.fx;
  const canAddSound = showFx && !doc.fx?.disabled.includes("sfx");
  const hook = doc.hookTitle?.trim() ? hookRange(doc) : null;
  const active = doc.segments[index] ?? doc.segments[0];
  const clampedSource = clamp(currentTime, active.start, active.end);
  const playhead = clamp(
    outputTime(doc, Math.min(index, doc.segments.length - 1), clampedSource),
    0,
    total,
  );
  const docRef = useRef(doc);
  docRef.current = doc;
  const totalRef = useRef(total);
  totalRef.current = total;
  const clampedSourceRef = useRef(clampedSource);
  clampedSourceRef.current = clampedSource;
  const assetDurationRef = useRef(asset.duration);
  assetDurationRef.current = asset.duration;
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;
  const at = useCallback((clientX: number) => {
    const box = lanes.current?.getBoundingClientRect();
    return box ? clamp((clientX - box.left) / box.width, 0, 1) * totalRef.current : 0;
  }, []);
  const seekOut = useCallback((time: number) => {
    const target = locate(docRef.current, time);
    select(target.index);
    seek(target.source);
  }, [select, seek]);
  const secondsPerPixel = useCallback(() => totalRef.current / (lanes.current?.getBoundingClientRect().width || 1), []);
  const getPlayheadSource = useCallback(() => clampedSourceRef.current, []);

  // Keep the playhead in view while zoomed in.
  useEffect(() => {
    const box = scroller.current;
    if (!box || zoom === 1) return;
    const x = (playhead / total) * box.scrollWidth;
    if (x < box.scrollLeft + 40 || x > box.scrollLeft + box.clientWidth - 40)
      box.scrollLeft = Math.max(0, x - box.clientWidth / 3);
  }, [playhead, total, zoom]);

  const range = mark === null ? null : markedRange(mark, playhead, total);
  const applyRange = (mode: "keep" | "remove") => {
    if (!range) return;
    pause();
    const next = editRange(doc, range, mode);
    if (typeof next === "string") {
      toast.error(t(`timeline.${next}`));
      return;
    }
    if (next === doc) return;
    const target = locate(next, mode === "keep" ? 0 : range.start);
    update(() => next);
    select(target.index);
    seek(target.source);
    selectBroll(null);
    selectFxCue?.(null);
  };
  // A session holds exactly the footage the clip was made from: say so when a cut is asked to go past it,
  // instead of quietly snapping back.
  const noteFootageLimit = useCallback((edge: "start" | "end") => {
    toast.info(t(edge === "start" ? "timeline.footageStart" : "timeline.footageEnd"), { id: "footage-limit" });
  }, [t]);
  const setEdge = (edge: "start" | "end", value: number) => {
    const beyond = beyondFootage(value, asset.duration);
    if (beyond) noteFootageLimit(beyond);
    update(d => trimSegment(d, active.id, edge, value, asset.duration), `trim-${active.id}-${edge}`);
  };
  const move = (direction: number) => {
    const target = index + direction;
    if (target < 0 || target >= doc.segments.length) return;
    update((d) => {
      const segments = [...d.segments];
      [segments[index], segments[target]] = [segments[target], segments[index]];
      return { ...d, segments };
    });
    select(target);
  };

  // Scrub: press on the ruler or empty track space and drag.
  const scrub = useRef<{ left: number; width: number; startScrollLeft: number } | null>(null);
  const scrubbing = useMemo<ScrubHandlers>(() => ({
    onPointerDown: (e: React.PointerEvent) => {
      if (e.target !== e.currentTarget || e.button !== 0) return;
      pause();
      const box = lanes.current?.getBoundingClientRect();
      const startScrollLeft = scroller.current?.scrollLeft ?? 0;
      scrub.current = box && box.width > 0
        ? { left: box.left, width: box.width, startScrollLeft }
        : { left: 0, width: 1, startScrollLeft };
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      seekOut(clamp((e.clientX - scrub.current.left) / scrub.current.width, 0, 1) * totalRef.current);
    },
    onPointerMove: (e: React.PointerEvent) => {
      const box = scrub.current;
      if (!box) return;
      if (!(e.buttons & 1)) {
        scrub.current = null;
        return;
      }
      const currentScrollLeft = scroller.current?.scrollLeft ?? box.startScrollLeft;
      const effectiveLeft = box.left - (currentScrollLeft - box.startScrollLeft);
      seekOut(clamp((e.clientX - effectiveLeft) / box.width, 0, 1) * totalRef.current);
    },
    onPointerUp: () => { scrub.current = null; },
    onPointerCancel: () => { scrub.current = null; },
    onLostPointerCapture: () => { scrub.current = null; },
  }), [pause, seekOut]);

  // Trim a clip by dragging its edge; the clips after it ripple.
  const trim = useRef<{ id: string; edge: "start" | "end"; x: number; start: number; end: number; scale: number; group: string; noted: boolean } | null>(null);
  const beginTrim = useCallback((e: React.PointerEvent, segmentIndex: number, edge: "start" | "end") => {
    if (e.button !== 0) return;
    e.stopPropagation();
    const segment = docRef.current.segments[segmentIndex];
    pause();
    select(segmentIndex);
    trim.current = {
      id: segment.id,
      edge,
      x: e.clientX,
      start: segment.start,
      end: segment.end,
      scale: secondsPerPixel(),
      group: `gesture:${uid()}`,
      noted: false,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }, [pause, secondsPerPixel, select]);
  const moveTrim = useCallback((e: React.PointerEvent) => {
    const d = trim.current;
    if (!d) return;
    if (!(e.buttons & 1)) {
      trim.current = null;
      return;
    }
    const delta = (e.clientX - d.x) * d.scale;
    // Pulling an edge outwards past the footage: once per drag, and only on a clear pull.
    if (!d.noted && beyondFootage(d[d.edge] + delta, assetDurationRef.current, 0.2) === d.edge) {
      d.noted = true;
      noteFootageLimit(d.edge);
    }
    update(current => trimSegment(current, d.id, d.edge, d[d.edge] + delta, assetDurationRef.current), d.group);
  }, [noteFootageLimit, update]);
  const endTrim = useCallback(() => {
    trim.current = null;
  }, []);

  const handleSelectFx = useCallback((id: string | null) => {
    selectFxCue?.(id);
    if (id) selectBroll(null);
  }, [selectBroll, selectFxCue]);
  const handleOpenFx = useCallback((id: string) => {
    selectFxCue?.(id);
    selectBroll(null);
    openFxCue?.(id);
  }, [openFxCue, selectBroll, selectFxCue]);

  const pieces = mappedBroll(doc);
  const [rulerWidth, setRulerWidth] = useState(640);
  useEffect(() => {
    if (!scroller.current) return;
    const observer = new ResizeObserver(([entry]) => setRulerWidth(entry.contentRect.width));
    observer.observe(scroller.current);
    return () => observer.disconnect();
  }, []);

  // Track headers are icons; the name is in the tooltip and accessible label.
  const header = (icon: React.ReactNode, label: string, height: string, control?: React.ReactNode) => (
    <div className={cn("flex items-center justify-center text-muted-foreground", height)}>
      {control ?? (
        <span role="img" aria-label={label} title={label}>
          {icon}
        </span>
      )}
    </div>
  );
  const thumbnailUrl = `${endpoint}/media/thumbnails.jpg${asset.mediaVersion ? `?v=${encodeURIComponent(asset.mediaVersion)}` : ""}`;

  return (
    <Panel aria-label={t("timeline.region")} className="flex min-h-0 flex-col lg:h-full">
      <div data-tour="studio-cuts" className="flex shrink-0 flex-wrap items-center gap-x-1 gap-y-1 px-3 pt-2 pb-1">
        {range ? (
          <>
            <ToolButton label={t("timeline.clearRange")} shortcut="Esc" size="icon-sm" onClick={toggleMark}>
              <CloseIcon />
            </ToolButton>
            {range.end - range.start < 0.00001 ? (
              <span className="px-2 text-xs text-muted-foreground">{t("timeline.rangeHint")}</span>
            ) : (
              <>
                <span className="px-2 font-mono text-xs tabular-nums text-sky-700 dark:text-sky-300">
                  {timecode(range.start)} – {timecode(range.end)}
                </span>
                <div className="flex flex-wrap gap-1 max-sm:order-last max-sm:w-full">
                  <ToolButton
                    label={t("timeline.removeRange")}
                    size="sm"
                    variant="outline"
                    disabled={range.end - range.start >= total}
                    onClick={() => applyRange("remove")}
                  >
                    <ClipIcon />{t("timeline.removeRange")}
                  </ToolButton>
                  <ToolButton
                    label={t("timeline.keepRange")}
                    size="sm"
                    variant="secondary"
                    disabled={range.end - range.start >= total}
                    onClick={() => applyRange("keep")}
                  >
                    <CropIcon />{t("timeline.keepRange")}
                  </ToolButton>
                </div>
              </>
            )}
          </>
        ) : (
          <>
            <ToolButton
              label={t("timeline.split")}
              shortcut="S"
              size="icon-sm"
              disabled={!canSplitSegment(doc, index, currentTime)}
              onClick={split}
            >
              <ClipIcon />
            </ToolButton>
            <ToolButton
              label={t("timeline.remove")}
              size="icon-sm"
              className="hover:text-destructive"
              disabled={doc.segments.length === 1}
              onClick={() => {
                const remaining = doc.segments.filter((s) => s.id !== active.id);
                const nextIndex = Math.max(0, Math.min(index - 1, remaining.length - 1));
                const nextSegment = remaining[nextIndex];
                update((d) => ({ ...d, segments: d.segments.filter((s) => s.id !== active.id) }));
                select(nextIndex);
                if (nextSegment && (currentTime < nextSegment.start || currentTime > nextSegment.end)) {
                  seek(nextSegment.start);
                }
              }}
            >
              <TrashIcon />
            </ToolButton>
            <ToolButton
              label={t("timeline.duplicate")}
              disabled={doc.segments.length >= MAX_SEGMENTS}
              size="icon-sm"
              onClick={() =>
                update((d) => ({
                  ...d,
                  segments: [...d.segments.slice(0, index + 1), { ...active, id: uid() }, ...d.segments.slice(index + 1)],
                }))
              }
            >
              <CopyIcon />
            </ToolButton>
            <ToolButton label={t("timeline.moveEarlier")} size="icon-sm" disabled={index === 0} onClick={() => move(-1)}>
              <ArrowLeftIcon />
            </ToolButton>
            <ToolButton
              label={t("timeline.moveLater")}
              size="icon-sm"
              disabled={index >= doc.segments.length - 1}
              onClick={() => move(1)}
            >
              <ArrowRightIcon />
            </ToolButton>
            <Separator orientation="vertical" className="mx-1.5 !h-4" />
            {(["in", "out"] as const).map((edge) => (
              <label
                key={edge}
                htmlFor={`studio-${edge}`}
                title={t("timeline.footageRange", { duration: timecode(asset.duration) })}
                className="flex items-center gap-1 text-xs text-muted-foreground"
              >
                {t(`timeline.${edge}`)}
                <TrimInput
                  id={`studio-${edge}`}
                  className="h-7 w-[4.5rem] rounded-md border-0 bg-stone-100 px-2 font-mono text-xs shadow-none [appearance:textfield] tabular-nums focus-visible:ring-2 dark:bg-stone-900 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                  aria-label={t(edge === "in" ? "timeline.inPoint" : "timeline.outPoint")}
                  type="number"
                  min={edge === "in" ? 0 : active.start + MIN_SEGMENT}
                  max={edge === "in" ? active.end - MIN_SEGMENT : asset.duration}
                  step="0.01"
                  onFocus={pause}
                  seconds={edge === "in" ? active.start : active.end}
                  commit={value => setEdge(edge === "in" ? "start" : "end", value)}
                />
              </label>
            ))}
            <ToolButton
              label={t("timeline.setIn")}
              hint={t("timeline.setInHint")}
              shortcut="I"
              size="sm"
              className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:text-foreground"
              onClick={() => setEdge("start", currentTime)}
            >
              {t("timeline.setIn")}
            </ToolButton>
            <ToolButton
              label={t("timeline.setOut")}
              hint={t("timeline.setOutHint")}
              shortcut="O"
              size="sm"
              className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:text-foreground"
              onClick={() => setEdge("end", currentTime)}
            >
              {t("timeline.setOut")}
            </ToolButton>
            <ToolButton label={t("timeline.mark")} hint={t("timeline.markHint")} shortcut="M" size="sm"
              className="h-7 rounded-md px-2 text-xs" onClick={toggleMark}>
              <FlagIcon />{t("timeline.mark")}
            </ToolButton>
          </>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          <span
            className="mr-2 font-mono text-xs text-muted-foreground tabular-nums max-xl:hidden"
            title={warped ? t("fxTimeline.finalDurationHint") : undefined}
          >
            {t(doc.segments.length === 1 ? "timeline.summaryOne" : "timeline.summaryOther", {
              count: doc.segments.length,
              duration: timecode(final),
            })}
          </span>
          {warped && (
            <span
              data-testid="timeline-final-duration"
              className="mr-2 rounded-full bg-rose-50 px-2 py-0.5 font-mono text-[11px] text-rose-900 tabular-nums xl:hidden dark:bg-rose-950 dark:text-rose-100"
              title={t("fxTimeline.finalDurationHint")}
            >
              {t("fxTimeline.finalDuration", { duration: timecode(final) })}
            </span>
          )}
          <ToolButton label={t("timeline.zoomOut")} size="icon-sm" disabled={zoom <= 1} onClick={() => setZoom((z) => Math.max(1, z / 1.5))}>
            <ZoomOutIcon />
          </ToolButton>
          <Slider
            aria-label={t("timeline.zoom")}
            className="w-20"
            min={1}
            max={12}
            step={0.25}
            value={[zoom]}
            onValueChange={([value]) => setZoom(value)}
          />
          <ToolButton label={t("timeline.zoomIn")} size="icon-sm" disabled={zoom >= 12} onClick={() => setZoom((z) => Math.min(12, z * 1.5))}>
            <ZoomInIcon />
          </ToolButton>
        </div>
      </div>
      <div className="flex min-h-0 flex-1 overflow-y-auto pr-3 pb-2">
        <div className="w-11 shrink-0 space-y-1">
          <div className="h-7" />
          {header(<LibraryIcon className="size-4" />, t("timeline.tracks.video"), TRACK.video)}
          {header(<ClapperIcon className="size-4" />, t("timeline.tracks.broll"), TRACK.broll)}
          {showFx &&
            header(
              <SparklesIcon className="size-4" />,
              t("fxTimeline.fxLane"),
              TRACK.fx,
              canAddSound ? (
                <button
                  type="button"
                  aria-label={t("fxTimeline.addSound")}
                  title={`${t("fxTimeline.fxLane")} · ${t("fxTimeline.addSoundHint")}`}
                  aria-expanded={soundPicker}
                  className="rounded-md p-1 hover:bg-accent hover:text-foreground"
                  onClick={() => setSoundPicker(true)}
                >
                  <SparklesIcon className="size-4" />
                </button>
              ) : undefined,
            )}
          {hook && header(<TextIcon className="size-4" />, t("captions.hookTitle"), TRACK.hook)}
          {header(
            null,
            t("timeline.tracks.captions"),
            TRACK.captions,
            <button
              type="button"
              aria-pressed={!doc.captions.enabled}
              aria-label={t(doc.captions.enabled ? "timeline.tracks.hideCaptions" : "timeline.tracks.showCaptions")}
              title={t(doc.captions.enabled ? "timeline.tracks.hideCaptions" : "timeline.tracks.showCaptions")}
              className="rounded-md p-1 hover:bg-accent hover:text-foreground"
              onClick={() => update((d) => ({ ...d, captions: { ...d.captions, enabled: !d.captions.enabled } }))}
            >
              {doc.captions.enabled ? <CaptionsIcon className="size-4" /> : <CaptionsOffIcon className="size-4" />}
            </button>,
          )}
          {header(
            <AudioIcon className="size-4" />,
            t("timeline.tracks.audio"),
            TRACK.audio,
            asset.hasAudio ? (
              <button
                type="button"
                aria-pressed={doc.muted}
                aria-label={t(doc.muted ? "timeline.tracks.unmute" : "timeline.tracks.mute")}
                title={t(doc.muted ? "timeline.tracks.unmute" : "timeline.tracks.mute")}
                className="rounded-md p-1 hover:bg-accent hover:text-foreground"
                onClick={() => update((d) => ({ ...d, muted: !d.muted }))}
              >
                {doc.muted ? <MuteIcon className="size-4" /> : <VolumeIcon className="size-4" />}
              </button>
            ) : undefined,
          )}
          {doc.fx?.music && header(<MusicIcon className="size-4" />, t("fxTimeline.musicLane"), TRACK.music)}
        </div>
        <div ref={scroller} className="min-w-0 flex-1 overflow-x-auto overflow-y-hidden">
          <div ref={lanes} className="relative space-y-1" style={{ width: `${zoom * 100}%` }}>
            <RulerLane total={total} zoom={zoom} rulerWidth={rulerWidth} scrubbing={scrubbing} />
            <VideoLane
              items={items}
              total={total}
              index={index}
              hasRange={Boolean(range)}
              thumbnailUrl={thumbnailUrl}
              duration={asset.duration}
              scrubbing={scrubbing}
              pause={pause}
              seekOut={seekOut}
              at={at}
              select={select}
              seek={seek}
              beginTrim={beginTrim}
              moveTrim={moveTrim}
              endTrim={endTrim}
            />
            <BRollTrack
              doc={doc}
              total={total}
              pieces={pieces}
              selected={brollId}
              select={selectBroll}
              seekOut={seekOut}
              update={update}
              add={addBroll}
              at={at}
              secondsPerPixel={secondsPerPixel}
              duration={asset.duration}
            />
            {showFx && (
              <FxTrack
                doc={doc}
                selected={fxCueId}
                select={handleSelectFx}
                open={handleOpenFx}
                seekOut={seekOut}
                update={update}
                at={at}
                secondsPerPixel={secondsPerPixel}
                duration={asset.duration}
                getPlayheadSource={getPlayheadSource}
                pickerOpen={soundPicker && canAddSound}
                setPickerOpen={setSoundPicker}
              />
            )}
            {hook && <HookTrack doc={doc} pause={pause} seek={seekOut} update={update} onDraft={onTextDraft} secondsPerPixel={secondsPerPixel} />}
            <CaptionLane
              doc={doc}
              total={total}
              duration={asset.duration}
              scrubbing={scrubbing}
              pause={pause}
              seekOut={seekOut}
              onTextDraft={onTextDraft}
              update={update}
            />
            <WaveformLane
              items={items}
              total={total}
              hasAudio={asset.hasAudio}
              waveform={asset.waveform}
              duration={asset.duration}
              muted={doc.muted}
              scrubbing={scrubbing}
            />
            {doc.fx?.music && <MusicTrack doc={doc} {...scrubbing} />}
            {range && (
              <div
                aria-hidden
                className="pointer-events-none absolute inset-y-0 z-10 min-w-0.5 border-x-2 border-sky-500 bg-sky-400/20"
                style={{ left: pct(range.start), width: pct(range.end - range.start) }}
              />
            )}
            <div aria-hidden className="pointer-events-none absolute inset-y-0 z-20 w-0.5 -translate-x-1/2 rounded-full bg-foreground" style={{ left: pct(playhead) }}>
              <div className="absolute top-1 left-1/2 size-3 -translate-x-1/2 rounded-full bg-foreground ring-2 ring-background" />
            </div>
          </div>
        </div>
      </div>
      <label className="sr-only" htmlFor="studio-playhead">
        {t("timeline.playhead")}
      </label>
      <input
        id="studio-playhead"
        className="sr-only focus:not-sr-only"
        type="range"
        min={0}
        max={total}
        step={1 / asset.fps}
        value={playhead}
        onChange={(e) => seekOut(Number(e.target.value))}
      />
    </Panel>

  );
});

/** Wait until commit so an empty or partially typed number never changes the cut. */
function TrimInput({ seconds, commit, ...props }: React.ComponentProps<typeof Input> & {
  seconds: number;
  commit: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <Input
      {...props}
      value={draft ?? Number(seconds.toFixed(2))}
      onChange={e => setDraft(e.target.value)}
      onBlur={() => {
        if (draft) commit(Number(draft));
        setDraft(null);
      }}
      onKeyDown={e => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") setDraft(null);
      }}
    />
  );
}

const BRollTrack = memo(function BRollTrack({
  doc,
  total,
  pieces,
  selected,
  select,
  seekOut,
  update,
  add,
  at,
  secondsPerPixel,
  duration,
}: {
  doc: EditDocument;
  total: number;
  pieces: ReturnType<typeof mappedBroll>;
  selected: string | null;
  select: (id: string | null) => void;
  seekOut: (time: number) => void;
  update: Props["update"];
  add?: (time: number) => void;
  at: (clientX: number) => number;
  secondsPerPixel: () => number;
  duration: number;
}) {
  const t = useTranslations("editor");
  const drag = useRef<{
    id: string;
    mode: "move" | "start" | "end";
    x: number;
    document: EditDocument;
    piece: ReturnType<typeof mappedBroll>[number];
    group: string;
    scale: number;
    moved: boolean;
  } | null>(null);
  const laneRef = useRef<HTMLDivElement>(null);
  const ignoreClick = useRef(false);
  const pct = (seconds: number) => `${(seconds / total) * 100}%`;
  const begin = (e: React.PointerEvent, piece: ReturnType<typeof mappedBroll>[number], mode: "move" | "start" | "end") => {
    const clip = piece.clip;
    e.stopPropagation();
    select(clip.id);
    ignoreClick.current = true;
    drag.current = { id: clip.id, mode, x: e.clientX, document: doc, piece, group: `gesture:${uid()}`, scale: secondsPerPixel(), moved: false };
    // Crossing a cut changes the piece's segment/key. Capture on the stable lane.
    laneRef.current?.setPointerCapture(e.pointerId);
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    if (!(e.buttons & 1)) {
      drag.current = null;
      return;
    }
    if (Math.abs(e.clientX - d.x) > 2) d.moved = true;
    if (!d.moved) return;
    const delta = (e.clientX - d.x) * d.scale;
    const placed = placeBrollOnTimeline(d.document, d.id, d.piece, d.mode, delta, duration);
    update(current => ({ ...current, broll: placed.broll }), d.group);
  };
  const end = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (d && !d.moved) seekOut(at(e.clientX));
  };
  return (
    <div
      role="group"
      aria-label={t("broll.laneLabel")}
      ref={laneRef}
      onPointerDown={e => { if (e.target === e.currentTarget) ignoreClick.current = false; }}
      onPointerMove={move}
      onPointerUp={end}
      onPointerCancel={() => (drag.current = null)}
      onLostPointerCapture={() => (drag.current = null)}
      className={cn("relative cursor-copy rounded-lg", TRACK.broll, pieces.length === 0 && "bg-stone-50 dark:bg-stone-900/50")}
      onClick={(e) => {
        if (ignoreClick.current) { ignoreClick.current = false; return; }
        if (e.target !== e.currentTarget) return;
        const time = at(e.clientX);
        select(null);
        seekOut(time);
        add?.(time);
      }}
    >
      {pieces.map((piece) => {
        const clip = piece.clip;
        return (
          <div
            key={JSON.stringify([piece.segmentId, clip.id])}
            role="button"
            tabIndex={0}
            aria-pressed={clip.id === selected}
            aria-label={t("broll.clipLabel", {
              query: clip.query || t("broll.untitled"),
              start: timecode(clip.start),
              end: timecode(clip.end),
            })}
            className={cn(
              "absolute inset-y-0 cursor-grab touch-none overflow-hidden rounded-lg bg-sky-100 bg-cover bg-center outline-none active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-ring dark:bg-sky-950",
              clip.id === selected && "ring-2 ring-sky-500",
            )}
            style={{
              left: pct(piece.start),
              width: pct(piece.end - piece.start),
              backgroundImage: clip.footage.thumbnail ? `url(${clip.footage.thumbnail})` : undefined,
            }}
            onPointerDown={(e) => begin(e, piece, "move")}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                select(clip.id);
                seekOut(piece.start + 0.001);
              }
            }}
          >
            <span className="pointer-events-none absolute inset-0 bg-gradient-to-r from-sky-950/60 to-sky-950/10" />
            <span className="pointer-events-none relative block truncate px-2 text-[11px] leading-8 font-medium text-white">
              {clip.query || t("broll.untitled")}
            </span>
            {(["start", "end"] as const).map((edge) => (
              <span
                key={edge}
                aria-hidden
                className={cn("absolute inset-y-0 w-2 cursor-ew-resize hover:bg-white/40", edge === "start" ? "left-0" : "right-0")}
                onPointerDown={(e) => begin(e, piece, edge)}
              />
            ))}
          </div>
        );
      })}
      {pieces.length === 0 && (
        <span className="pointer-events-none absolute inset-0 flex items-center px-2.5 text-[11px] text-muted-foreground">
          {t("broll.laneEmpty")}
        </span>
      )}
    </div>
  );
}, (prev, next) =>
  prev.doc.segments === next.doc.segments &&
  prev.doc.broll === next.doc.broll &&
  prev.total === next.total &&
  prev.pieces === next.pieces &&
  prev.selected === next.selected &&
  prev.select === next.select &&
  prev.seekOut === next.seekOut &&
  prev.update === next.update &&
  prev.add === next.add &&
  prev.at === next.at &&
  prev.secondsPerPixel === next.secondsPerPixel &&
  prev.duration === next.duration,
);
