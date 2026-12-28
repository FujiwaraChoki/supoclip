"use client";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import {
  AlignIcon, BookmarkIcon, CaptionsIcon, ClapperIcon, CropIcon, HighlightIcon, InfoIcon, MoveIcon, PaletteIcon,
  PlayIcon, PlusIcon, RestartIcon, SparklesIcon, TrashIcon, VolumeIcon,
} from "@/components/icons";
import { toast } from "sonner";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  DEFAULT_EFFECTS,
  activeWordIdAt,
  captionAt,
  captionKey,
  captionTransform,
  clamp,
  framingRoom,
  manualFraming,
  outputSize,
  replaceWords,
  setCaptionVisualSize,
  textTransform,
  uid,
  usesGeneratedLayout,
  type CaptionWord,
  type EditDocument,
  type CaptionStyle,
  type CaptionTransform,
  type EditorState,
  type Segment,
} from "@/lib/editor/document";
import { fxCaptionRowShift } from "@/lib/editor/render";
import { joinWords } from "@/lib/fx/core/spacing";
import { isFxTemplate } from "@/lib/fx/core/types";
import { offeredFxTemplates } from "@/lib/fx/edit-style-request";
import { cn } from "@/lib/utils";
import { useEditStylesInfo } from "@/components/edit-intensity";
import { LogoControls } from "@/components/branding/logo-controls";
import type { LogoPlacement } from "@/lib/brand-logo";
import { editorMessage, Field, Panel, Range, Section } from "./studio-ui";
import { BRollPanel } from "./broll-panel";
import { CaptionTemplatePicker } from "./caption-template-picker";
import { FxLookControls, FxPanel, useFxEditor } from "./fx-panel";
export type InspectorTab = "captions" | "framing" | "broll" | "audio" | "effects" | "edits";

const TABS = [
  ["captions", CaptionsIcon],
  ["framing", CropIcon],
  ["broll", ClapperIcon],
  ["audio", VolumeIcon],
  ["effects", PaletteIcon],
  ["edits", SparklesIcon],
] as const;

function ColorField({
  label,
  inputLabel,
  value,
  onChange,
}: {
  label: string;
  inputLabel: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      <div className="flex h-9 items-center gap-2 rounded-md bg-foreground/[0.05] pl-1.5 pr-2 focus-within:ring-[3px] focus-within:ring-ring/50">
        <input
          aria-label={inputLabel}
          type="color"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="size-6 shrink-0 cursor-pointer rounded border-0 ring-1 ring-border bg-transparent p-0 outline-none [&::-moz-color-swatch]:rounded [&::-moz-color-swatch]:border-0 [&::-webkit-color-swatch]:rounded [&::-webkit-color-swatch]:border-0 [&::-webkit-color-swatch-wrapper]:p-0"
        />
        <span className="font-mono text-xs uppercase text-muted-foreground">
          {value}
        </span>
      </div>
    </Field>
  );
}

function SwitchRow({
  id,
  label,
  checked,
  onChange,
}: {
  id: string;
  label: ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <Label htmlFor={id} className="text-sm font-normal">
        {label}
      </Label>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

const VIRTUALIZE_WORDS_THRESHOLD = 40;
const WORD_ROW_STRIDE = 60;
const WORD_OVERSCAN = 3;

const TranscriptWordRow = memo(function TranscriptWordRow({
  word,
  index,
  totalWords,
  isCurrent,
  playable,
  duration,
  virtualized,
  onSeek,
  onChangeText,
  onToggleHighlight,
  onDelete,
  onChangeStart,
  onSortWords,
  onChangeEnd,
  onFocusWord,
  onBlurWord,
}: {
  word: CaptionWord;
  index: number;
  totalWords: number;
  isCurrent: boolean;
  playable: boolean;
  duration: number;
  virtualized: boolean;
  onSeek: (start: number, end: number) => void;
  onChangeText: (wordId: string, text: string) => void;
  onToggleHighlight: (wordId: string) => void;
  onDelete: (wordId: string) => void;
  onChangeStart: (wordId: string, value: number) => void;
  onSortWords: (wordId: string) => void;
  onChangeEnd: (wordId: string, value: number) => void;
  onFocusWord: (wordId: string) => void;
  onBlurWord: () => void;
}) {
  const t = useTranslations("editor");
  return (
    <li
      aria-setsize={totalWords}
      aria-posinset={index + 1}
      onFocus={() => onFocusWord(word.id)}
      onBlur={onBlurWord}
      style={virtualized ? { position: "absolute", top: index * WORD_ROW_STRIDE, left: 0, right: 0, height: 56 } : undefined}
      className={cn(
        "group grid grid-cols-[28px_minmax(0,1fr)_auto] items-center gap-x-1 rounded-md py-1 pr-1 transition-colors hover:bg-accent/60",
        virtualized && "box-border",
        isCurrent && "bg-accent",
      )}
    >
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("captions.seekWord", { n: index + 1 })}
        title={t("captions.seekWordTitle")}
        disabled={!playable}
        onClick={() => onSeek(word.start, word.end)}
        className="size-7 text-muted-foreground"
      >
        <PlayIcon className="size-3" />
      </Button>
      <input
        className="h-7 min-w-0 rounded-sm bg-transparent px-1.5 text-sm outline-none focus:bg-background focus:ring-2 focus:ring-ring/50"
        aria-label={t("captions.word", { n: index + 1 })}
        maxLength={120}
        value={word.text}
        onChange={(e) => onChangeText(word.id, e.target.value)}
      />
      <span className="flex items-center">
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("captions.highlightWord", { n: index + 1 })}
          aria-pressed={word.highlight}
          className={cn(
            "size-7",
            word.highlight
              ? "bg-yellow-100 text-yellow-800 hover:bg-yellow-200"
              : "text-muted-foreground",
          )}
          onClick={() => onToggleHighlight(word.id)}
        >
          <HighlightIcon className="size-3.5" />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("captions.deleteWord", { n: index + 1 })}
          className="size-7 text-muted-foreground hover:text-destructive"
          onClick={() => onDelete(word.id)}
        >
          <TrashIcon className="size-3.5" />
        </Button>
      </span>
      <div className="col-start-2 col-span-2 flex items-center gap-1.5 px-1.5 text-[11px] text-muted-foreground tabular-nums">
        <input
          aria-label={t("captions.wordStart", { n: index + 1 })}
          className="w-14 [appearance:textfield] rounded-sm bg-transparent px-1 outline-none hover:bg-background focus:bg-background focus:ring-2 focus:ring-ring/50 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
          type="number"
          min={0}
          max={Math.max(0, word.end - 0.01)}
          step="0.01"
          value={Number(word.start.toFixed(2))}
          onChange={(e) => {
            if (e.target.value === "") return;
            const value = Number(e.target.value);
            if (!Number.isFinite(value)) return;
            onChangeStart(word.id, value);
          }}
          onBlur={() => onSortWords(word.id)}
        />
        <span aria-hidden>→</span>
        <input
          aria-label={t("captions.wordEnd", { n: index + 1 })}
          className="w-14 [appearance:textfield] rounded-sm bg-transparent px-1 outline-none hover:bg-background focus:bg-background focus:ring-2 focus:ring-ring/50 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
          type="number"
          min={word.start + 0.01}
          max={duration}
          step="0.01"
          value={Number(word.end.toFixed(2))}
          onChange={(e) => {
            if (e.target.value === "") return;
            const value = Number(e.target.value);
            if (!Number.isFinite(value)) return;
            onChangeEnd(word.id, value);
          }}
        />
      </div>
    </li>
  );
});

const TranscriptWordList = memo(function TranscriptWordList({
  words,
  segments,
  activeWordId,
  duration,
  seek,
  update,
}: {
  words: CaptionWord[];
  segments: Segment[];
  activeWordId: string | null;
  duration: number;
  seek: (value: number, end?: number) => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [focusedWordId, setFocusedWordId] = useState<string | null>(null);
  const virtualized = words.length > VIRTUALIZE_WORDS_THRESHOLD;

  // Keep React scrollTop in sync with the stable scroll container across virtualization/length transitions.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const nextTop = virtualized
      ? Math.min(el.scrollTop, Math.max(0, words.length * WORD_ROW_STRIDE - 288))
      : el.scrollTop;
    if (el.scrollTop !== nextTop) el.scrollTop = nextTop;
    setScrollTop(nextTop);
  }, [virtualized, words.length]);

  const handleChangeText = useCallback((wordId: string, text: string) => {
    update(
      (d) => ({
        ...d,
        words: d.words.map((w) => (w.id === wordId ? { ...w, text } : w)),
      }),
      `word-${wordId}`,
    );
  }, [update]);

  const handleToggleHighlight = useCallback((wordId: string) => {
    update((d) => ({
      ...d,
      words: d.words.map((w) => (w.id === wordId ? { ...w, highlight: !w.highlight } : w)),
    }));
  }, [update]);

  const handleDelete = useCallback((wordId: string) => {
    update((d) => ({
      ...d,
      words: d.words.filter((w) => w.id !== wordId),
    }));
  }, [update]);

  const handleChangeStart = useCallback((wordId: string, value: number) => {
    update(
      (d) => ({
        ...d,
        words: d.words.map((w) =>
          w.id === wordId
            ? { ...w, start: clamp(value, 0, Math.max(0, w.end - 0.01)) }
            : w,
        ),
      }),
      `timing-${wordId}`,
    );
  }, [update]);

  const handleSortWords = useCallback((wordId: string) => {
    update(
      (d) => {
        const sorted = [...d.words].sort((a, b) => a.start - b.start);
        const changed = sorted.some((w, idx) => w.id !== d.words[idx]?.id);
        return changed ? { ...d, words: sorted } : d;
      },
      `timing-${wordId}`,
    );
  }, [update]);

  const handleChangeEnd = useCallback((wordId: string, value: number) => {
    update(
      (d) => ({
        ...d,
        words: d.words.map((w) =>
          w.id === wordId
            ? { ...w, end: clamp(value, Math.min(duration, w.start + 0.01), duration) }
            : w,
        ),
      }),
      `timing-${wordId}`,
    );
  }, [duration, update]);

  const handleFocusWord = useCallback((wordId: string) => setFocusedWordId(wordId), []);
  const handleBlurWord = useCallback(() => {
    setFocusedWordId((current) => {
      if (!current) return null;
      const container = scrollRef.current;
      if (container && container.contains(document.activeElement)) return current;
      return null;
    });
  }, []);

  const indices: number[] = [];
  if (virtualized) {
    // Container is capped at max-h-72 (288px); render visible rows + overscan + focused row.
    const maxScroll = Math.max(0, words.length * WORD_ROW_STRIDE - 288);
    const effectiveScrollTop = Math.min(scrollTop, maxScroll);
    const start = Math.max(0, Math.floor(effectiveScrollTop / WORD_ROW_STRIDE) - WORD_OVERSCAN);
    const visibleCount = Math.ceil(288 / WORD_ROW_STRIDE) + WORD_OVERSCAN * 2;
    const end = Math.min(words.length - 1, start + visibleCount);
    const focusedIndex = focusedWordId ? words.findIndex((w) => w.id === focusedWordId) : -1;
    if (focusedIndex >= 0 && focusedIndex < start) indices.push(focusedIndex);
    for (let i = start; i <= end; i++) indices.push(i);
    if (focusedIndex > end) indices.push(focusedIndex);
  } else {
    for (let i = 0; i < words.length; i++) indices.push(i);
  }

  const rows = indices.map((i) => {
    const word = words[i];
    const playable = segments.some((s) => s.start < word.end && word.start < s.end);
    return (
      <TranscriptWordRow
        key={word.id}
        word={word}
        index={i}
        totalWords={words.length}
        isCurrent={word.id === activeWordId}
        playable={playable}
        duration={duration}
        virtualized={virtualized}
        onSeek={seek}
        onChangeText={handleChangeText}
        onToggleHighlight={handleToggleHighlight}
        onDelete={handleDelete}
        onChangeStart={handleChangeStart}
        onSortWords={handleSortWords}
        onChangeEnd={handleChangeEnd}
        onFocusWord={handleFocusWord}
        onBlurWord={handleBlurWord}
      />
    );
  });

  return (
    <div
      ref={scrollRef}
      onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
      className="max-h-72 overflow-y-auto rounded-lg bg-muted p-1"
    >
      <ol
        className={virtualized ? "relative" : "space-y-1"}
        style={virtualized ? { height: Math.max(0, words.length * WORD_ROW_STRIDE - 4) } : undefined}
      >
        {rows}
      </ol>
    </div>
  );
});

interface Props {
  doc: EditDocument;
  asset: EditorState;
  /** Controlled tab (the studio tour opens "edits" through it). */
  tab: InspectorTab;
  onTabChange?: (tab: InspectorTab) => void;
  /** @deprecated Use `onTabChange`. */
  setTab?: (tab: InspectorTab) => void;
  /** Stored id of the dynamic-edit cue selected on the timeline; the Edits tab shows its editor. */
  fxCueId?: string | null;
  selectFxCue?: (id: string | null) => void;
  /** Called when a face analysis finished, so the session's face track can be reloaded. */
  onFxAnalysisReady?: () => void;
  /** Flush pending draft edits to the server (e.g. before starting face analysis). */
  save?: () => Promise<void>;
  time: number;
  editTime: number;
  /** Optional ref for reading the latest source time on click when Inspector skips playhead re-renders. */
  timeRef?: React.RefObject<number>;
  seek: (value: number, end?: number) => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  applyAll: (style: CaptionStyle) => Promise<void>;
  /** Put this logo on the project's other clips too. */
  applyLogoToAll?: (logo: LogoPlacement) => Promise<void>;
  /** Whose workspace the logo is in. */
  taskId?: string;
  endpoint: string;
  brollId: string | null;
  selectBroll: (id: string | null) => void;
}

function activeCaptionKeyAt(doc: EditDocument, editTime: number): string | null {
  const active = captionAt(doc, editTime);
  return active ? captionKey(doc, active) : null;
}

function areInspectorPropsEqual(prev: Props, next: Props): boolean {
  if (
    prev.doc !== next.doc ||
    prev.asset !== next.asset ||
    prev.tab !== next.tab ||
    prev.fxCueId !== next.fxCueId ||
    prev.brollId !== next.brollId ||
    prev.endpoint !== next.endpoint ||
    prev.onTabChange !== next.onTabChange ||
    prev.setTab !== next.setTab ||
    prev.selectFxCue !== next.selectFxCue ||
    prev.selectBroll !== next.selectBroll ||
    prev.onFxAnalysisReady !== next.onFxAnalysisReady ||
    prev.save !== next.save ||
    prev.seek !== next.seek ||
    prev.update !== next.update ||
    prev.applyAll !== next.applyAll ||
    prev.applyLogoToAll !== next.applyLogoToAll ||
    prev.taskId !== next.taskId ||
    prev.timeRef !== next.timeRef
  ) {
    return false;
  }
  if (next.tab === "broll") return prev.time === next.time;
  // "edits" falls back to showing "captions" when dynamic edits are unavailable on a plain draft.
  const showsCaptions =
    next.tab === "captions" ||
    (next.tab === "edits" && !next.doc.fx && !isFxTemplate(next.doc.captions.template));
  if (showsCaptions) {
    if (
      activeWordIdAt(next.doc, prev.time) !== activeWordIdAt(next.doc, next.time) ||
      activeCaptionKeyAt(next.doc, prev.editTime) !== activeCaptionKeyAt(next.doc, next.editTime)
    ) {
      return false;
    }
    if (next.doc.captionRows && isFxTemplate(next.doc.captions.template)) {
      const out = outputSize(next.doc, next.asset.width, next.asset.height);
      if (
        fxCaptionRowShift(next.doc, out.width, out.height, prev.editTime, next.asset.captionLooks) !==
        fxCaptionRowShift(next.doc, out.width, out.height, next.editTime, next.asset.captionLooks)
      ) {
        return false;
      }
    }
    return true;
  }
  return true;
}

export const Inspector = memo(function Inspector({
  doc,
  asset,
  tab,
  onTabChange,
  setTab,
  fxCueId,
  selectFxCue,
  onFxAnalysisReady,
  save,
  time,
  editTime,
  timeRef,
  seek,
  update,
  applyAll,
  applyLogoToAll,
  taskId,
  endpoint,
  brollId,
  selectBroll,
}: Props) {
  const t = useTranslations("editor");
  const tHome = useTranslations("home");
  const changeTab = onTabChange ?? setTab;
  const editStyles = useEditStylesInfo();
  const fxEditor = useFxEditor({ endpoint, doc, update, save });
  // Dynamic edits show for users who may turn them on, and on any draft that already has them.
  const fxAvailable = editStyles?.enabled === true || !!doc.fx || isFxTemplate(doc.captions.template);
  const tabs = TABS.filter(([id]) => id !== "edits" || fxAvailable);
  const shownTab: InspectorTab = tab === "edits" && !fxAvailable ? "captions" : tab;
  // Selecting an edit on the timeline brings its editor into view.
  useEffect(() => {
    if (fxCueId && fxAvailable && tab !== "edits") changeTab?.("edits");
    // Only a new selection moves the tab; switching tabs afterwards is the user's choice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fxCueId]);
  const fxEditorRef = useRef(fxEditor);
  fxEditorRef.current = fxEditor;
  const docRef = useRef(doc);
  docRef.current = doc;
  const changeTemplate = useCallback((template: string) => {
    const change = (d: EditDocument): EditDocument => ({ ...d, captions: { ...d.captions, template } });
    const currentDoc = docRef.current;
    // Animated templates draw their accents from the edit plan: resolve whenever one is involved,
    // preserving any pending needsPlan style instead of resetting it to storedStyle(doc).
    if (isFxTemplate(template) || isFxTemplate(currentDoc.captions.template) || currentDoc.fx)
      void fxEditorRef.current.apply(fxEditorRef.current.style, change, { keepChangeOnNeedsPlan: true });
    else update(change);
  }, [update]);
  const activeCaption = shownTab === "captions" ? captionAt(doc, editTime) : undefined;
  const captionId = activeCaption ? captionKey(doc, activeCaption) : undefined;
  const placement: CaptionTransform = activeCaption ? captionTransform(doc, activeCaption) : textTransform(doc, "captions");
  const captionSize = (placement.size ?? doc.captions.size) * placement.scale;
  // A caption on a per-shot row (interview clips) shows where it is drawn until it gets its own position.
  const outSize = outputSize(doc, asset.width, asset.height);
  const rowShift = shownTab === "captions" && activeCaption && captionId && !doc.captionTransforms?.[captionId]
    ? fxCaptionRowShift(doc, outSize.width, outSize.height, editTime, asset.captionLooks) : 0;
  const activeWordId = shownTab === "captions" ? activeWordIdAt(doc, time) : null;
  const offeredTemplates = useMemo(() => offeredFxTemplates(editStyles), [editStyles]);
  const scriptWords = useRef(doc.words);
  const [script, setScript] = useState<string | null>(null),
    [applying, setApplying] = useState(false);
  const caption = (change: Partial<CaptionStyle>, group = "caption-style") =>
    update((d) => ({ ...d, captions: { ...d.captions, ...change } }), group);
  // The generated layout is one finished picture: it can be zoomed, and moved only once zoomed in.
  const generatedLayout = usesGeneratedLayout(doc, asset);
  const room = framingRoom(doc, asset);
  const noRoomHint = generatedLayout ? t("framing.generatedNoRoom") : t("framing.noRoom");
  return (
    <Panel
      aria-label={t("inspector.tools")}
      className="flex flex-col lg:h-full lg:min-h-0"
    >
      <Tabs
        value={shownTab}
        onValueChange={(value) => changeTab?.(value as InspectorTab)}
        className="gap-0 lg:min-h-0 lg:flex-1"
      >
        <div className="p-2">
          <TabsList className={cn("grid w-full rounded-xl bg-stone-100 p-1 group-data-[orientation=horizontal]/tabs:h-auto dark:bg-stone-900", tabs.length === 6 ? "grid-cols-6" : "grid-cols-5")}>
            {tabs.map(([id, Icon]) => {
              const trigger = {
                value: id,
                className: "h-auto min-w-0 flex-col gap-1 rounded-lg px-0.5 py-1.5 text-[11px] text-muted-foreground data-[state=active]:text-foreground data-[state=active]:shadow-[0_1px_2px_rgb(0_0_0/0.08)]",
                children: <><Icon />{t(`tabs.${id}`)}</>,
              };
              // The studio tours open a tab and point at its trigger.
              return id === "edits"
                ? <TabsTrigger key={id} data-tour="studio-edits-tab" {...trigger} />
                : id === "framing"
                  ? <TabsTrigger key={id} data-tour="studio-framing-tab" {...trigger} />
                  : <TabsTrigger key={id} {...trigger} />;
            })}
          </TabsList>
        </div>
        <div className="lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
          <TabsContent value="captions" className="space-y-6 p-4">
            {fxAvailable && (
              <Section
                title={t("captionTemplates.title")}
                description={t("captionTemplates.description")}
              >
                <CaptionTemplatePicker
                  value={doc.captions.template}
                  looks={asset.captionLooks}
                  offered={offeredTemplates}
                  onChange={changeTemplate}
                  disabled={fxEditor.busy === "plan"}
                />
                {fxEditor.error && shownTab === "captions" && (
                  <p className="text-xs text-destructive" role="alert">{fxEditor.error}</p>
                )}
              </Section>
            )}
            <Section
              title={t("captions.styleTitle")}
              description={t("captions.styleDescription")}
              action={
                <Switch
                  aria-label={t("captions.show")}
                  checked={doc.captions.enabled}
                  onCheckedChange={(enabled) => caption({ enabled })}
                />
              }
            >
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    ["clean", false, "#FFFFFF"],
                    ["highlight", true, "#FACC15"],
                    ["pop", true, "#A3E635"],
                  ] as const
                ).map(([name, background, accent]) => {
                  const active =
                    doc.captions.background === background &&
                    doc.captions.accent.toUpperCase() === accent;
                  return (
                    <button
                      key={name}
                      aria-pressed={active}
                      className={cn(
                        "rounded-xl p-1.5 text-left transition-colors outline-none hover:bg-muted focus-visible:ring-[3px] focus-visible:ring-ring/50",
                        active && "bg-accent hover:bg-accent",
                      )}
                      onClick={() => caption({ background, accent })}
                    >
                      <span className="flex h-10 items-center justify-center rounded-md bg-stone-900 text-xs font-bold text-white">
                        <span
                          className={cn(
                            "px-1",
                            background && "rounded-sm bg-black/60",
                          )}
                        >
                          {t("captions.sampleLead")}{" "}
                          <span style={{ color: accent }}>{t("captions.sampleAccent")}</span>
                        </span>
                      </span>
                      <span className="block px-0.5 pt-1.5 text-xs font-medium">
                        {t(`captions.styles.${name}`)}
                      </span>
                    </button>
                  );
                })}
              </div>
              <Field label={t("captions.font")}>
                <Select
                  value={doc.captions.font}
                  onValueChange={(font) =>
                    caption({ font: font as CaptionStyle["font"] })
                  }
                >
                  <SelectTrigger aria-label={t("captions.fontAria")} className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="TikTokSans-Regular">TikTok Sans</SelectItem>
                    <SelectItem value="TikTokSans-Bold">TikTok Sans Bold</SelectItem>
                    <SelectItem value="Poppins-ExtraBold">
                      Poppins Extra Bold
                    </SelectItem>
                    <SelectItem value="THEBOLDFONT">The Bold Font</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Range
                label={t("captions.size")}
                value={Math.round(captionSize)}
                min={Math.min(20, Math.round(captionSize))}
                max={Math.max(132, Math.round(captionSize))}
                onChange={(size) => update(current => setCaptionVisualSize(current, size, captionId), `caption-size:${captionId ?? "all"}`)}
              />
              <Range
                label={t("captions.position")}
                value={(doc.captions.y + placement.y + rowShift) * 100}
                min={0}
                max={100}
                unit="%"
                onChange={(y) => update(current => {
                  const transform = { ...(captionId ? current.captionTransforms?.[captionId] : undefined) ?? textTransform(current, "captions"), y: y / 100 - current.captions.y };
                  return captionId ? { ...current, captionTransforms: { ...current.captionTransforms, [captionId]: transform } } : { ...current, textTransforms: { ...current.textTransforms, captions: transform } };
                }, `caption-position:${captionId ?? "all"}`)}
              />
              <div className="grid grid-cols-2 gap-3">
                <ColorField
                  label={t("captions.text")}
                  inputLabel={t("captions.textColor")}
                  value={doc.captions.color}
                  onChange={(color) => caption({ color })}
                />
                <ColorField
                  label={t("captions.highlight")}
                  inputLabel={t("captions.highlightColor")}
                  value={doc.captions.accent}
                  onChange={(accent) => caption({ accent })}
                />
              </div>
              <SwitchRow
                id="caption-background"
                label={t("captions.background")}
                checked={doc.captions.background}
                onChange={(background) => caption({ background })}
              />
              <SwitchRow
                id="caption-karaoke"
                label={t("captions.karaoke")}
                checked={!!doc.captions.karaoke}
                onChange={(karaoke) => caption({ karaoke })}
              />
              <SwitchRow
                id="caption-uppercase"
                label={t("captions.uppercase")}
                checked={!!doc.captions.uppercase}
                onChange={(uppercase) => caption({ uppercase })}
              />
              <div className="flex items-center justify-between gap-3">
                <Label className="text-sm font-normal">{t("captions.wordsPerCaption")}</Label>
                <Select
                  value={String(doc.captions.wordsPerLine)}
                  onValueChange={(n) => caption({ wordsPerLine: Number(n) })}
                >
                  <SelectTrigger
                    size="sm"
                    aria-label={t("captions.wordsPerCaption")}
                    className="w-16 tabular-nums"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                      <SelectItem key={n} value={String(n)}>
                        {n}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    const effectiveStyle: CaptionStyle = {
                      ...doc.captions,
                      size: clamp(Math.round(captionSize), 20, 132),
                      y: clamp(Number((doc.captions.y + placement.y + rowShift).toFixed(4)), 0.1, 0.9),
                    };
                    try {
                      localStorage.setItem(
                        "supoclip-caption-style",
                        JSON.stringify(effectiveStyle),
                      );
                      toast.success(t("captions.saved"));
                    } catch {
                      toast.error(t("captions.saveFailed"));
                    }
                  }}
                >
                  <BookmarkIcon />
                  {t("captions.saveStyle")}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    try {
                      const raw = JSON.parse(
                        localStorage.getItem("supoclip-caption-style") ||
                          "null",
                      );
                      if (!raw?.font || !raw?.size) {
                        toast.info(t("captions.saveFirst"));
                        return;
                      }
                      const nextStyle: CaptionStyle = {
                        ...doc.captions,
                        ...raw,
                        template:
                          isFxTemplate(raw.template) && !fxAvailable
                            ? doc.captions.template
                            : (raw.template ?? doc.captions.template),
                      };
                      const applyStyle = (d: EditDocument): EditDocument => {
                        const nextTextTransforms = d.textTransforms ? { ...d.textTransforms } : undefined;
                        if (nextTextTransforms) delete nextTextTransforms.captions;
                        return {
                          ...d,
                          captions: nextStyle,
                          ...(nextTextTransforms ? { textTransforms: nextTextTransforms } : {}),
                          ...(d.captionTransforms ? { captionTransforms: {} } : {}),
                        };
                      };
                      if (isFxTemplate(nextStyle.template) || isFxTemplate(doc.captions.template) || doc.fx) {
                        void fxEditor.apply(fxEditor.style, applyStyle, { keepChangeOnNeedsPlan: true });
                      } else {
                        update(applyStyle, "caption-style");
                      }
                    } catch {
                      toast.error(t("captions.loadFailed"));
                    }
                  }}
                >
                  {t("captions.loadStyle")}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  className="col-span-2"
                  disabled={applying}
                  onClick={async () => {
                    setApplying(true);
                    const effectiveStyle: CaptionStyle = {
                      ...doc.captions,
                      size: clamp(Math.round(captionSize), 20, 132),
                      y: clamp(Number((doc.captions.y + placement.y + rowShift).toFixed(4)), 0.1, 0.9),
                    };
                    try {
                      await applyAll(effectiveStyle);
                    } finally {
                      setApplying(false);
                    }
                  }}
                >
                  {applying ? t("captions.applying") : t("captions.applyAll")}
                </Button>
              </div>
            </Section>
            <Section
              title={t("captions.hookTitle")}
              description={t("captions.hookDescription")}
            >
              <Input
                aria-label={t("captions.hookTitle")}
                maxLength={200}
                placeholder={t("captions.hookPlaceholder")}
                value={doc.hookTitle ?? ""}
                onChange={(e) => {
                  const hookTitle = e.target.value;
                  update((d) => ({ ...d, hookTitle }), "hook-title");
                }}
              />
            </Section>
            <Section
              title={
                <>
                  {t("captions.transcript")}{" "}
                  <span className="font-normal text-muted-foreground">
                    · {t("captions.wordCount", { count: doc.words.length })}
                  </span>
                </>
              }
              description={t("captions.transcriptDescription")}
              action={
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7 px-2 text-xs"
                  onClick={() => {
                    scriptWords.current = doc.words;
                    setScript(
                      script === null
                        ? joinWords(doc.words.map((w) => w.text))
                        : null,
                    );
                  }}
                >
                  {script === null ? t("captions.editScript") : t("captions.closeScript")}
                </Button>
              }
            >
              {script !== null && (
                <div className="space-y-2 rounded-lg bg-muted p-3">
                  <Textarea
                    className="min-h-24 bg-background text-sm"
                    aria-label={t("captions.scriptAria")}
                    value={script}
                      onChange={(e) => {
                        const text = e.target.value;
                        setScript(text);
                        try {
                          update(
                            (d) => {
                              // Re-anchor against current words when external edits changed them
                              // (e.g., highlight toggles, timing tweaks, or word deletions).
                              const baseWords = d.words.length === scriptWords.current.length &&
                                d.words.every((w, i) => w.id === scriptWords.current[i].id)
                                ? d.words.map((w, i) => ({ ...scriptWords.current[i], highlight: w.highlight, start: w.start, end: w.end }))
                                : d.words;
                              return {
                                ...d,
                                words: replaceWords(baseWords, text, asset.duration),
                              };
                            },
                            "script",
                          );
                        } catch (error) {
                          toast.error(editorMessage(t, (error as Error).message));
                        }
                      }}
                  />
                  <div className="flex items-center justify-between gap-3">
                    <p className="text-xs text-muted-foreground">
                      {t("captions.scriptHint")}
                    </p>
                    <Button
                      size="sm"
                      onClick={() => {
                        try {
                          const currentText = joinWords(doc.words.map((w) => w.text)).trim().replace(/\s+/g, " ");
                          const targetText = script.trim().replace(/\s+/g, " ");
                          if (currentText !== targetText) {
                            update((d) => ({
                              ...d,
                              words: replaceWords(
                                d.words,
                                script,
                                asset.duration,
                              ),
                            }));
                          }
                          setScript(null);
                        } catch (e) {
                          toast.error(editorMessage(t, (e as Error).message));
                        }
                      }}
                    >
                      {t("captions.applyScript")}
                    </Button>
                  </div>
                </div>
              )}
              <TranscriptWordList
                words={doc.words}
                segments={doc.segments}
                activeWordId={activeWordId}
                duration={asset.duration}
                seek={seek}
                update={update}
              />
              <Button
                size="sm"
                variant="outline"
                className="w-full"
                onClick={() => {
                  const at = timeRef?.current ?? time;
                  update((d) => ({
                    ...d,
                    words: [
                      ...d.words,
                      {
                        id: uid(),
                        text: t("captions.newWord"),
                        start: Math.min(at, asset.duration - 0.1),
                        end: Math.min(asset.duration, at + 0.5),
                        highlight: false,
                      },
                    ].sort((a, b) => a.start - b.start),
                  }));
                }}
              >
                <PlusIcon />
                {t("captions.addWord")}
              </Button>
            </Section>
          </TabsContent>
          <TabsContent value="framing" className="space-y-6 p-4">
            <Section
              title={t("framing.title")}
              description={t(generatedLayout ? "framing.generatedDescription" : room.x || room.y ? "framing.description" : "framing.noRoomDescription")}
            >
              {asset.landscapeRecommended && doc.framing.aspect !== "original" && <Alert><InfoIcon /><AlertDescription>
                {t("framing.landscapeHint")}
                <Button variant="outline" size="sm" className="mt-2 w-full" onClick={() => update(current => ({ ...current, framing: { ...current.framing, aspect: "original", fit: "contain", zoom: 1, x: .5, y: .5 } }))}>{t("framing.useLandscape")}</Button>
              </AlertDescription></Alert>}
              {generatedLayout && (
                <Alert data-testid="reframe-notice">
                  <MoveIcon />
                  <AlertDescription>
                    {t("framing.reframeHint")}
                    <Button
                      size="sm"
                      className="mt-2 w-full"
                      onClick={() => update((current) => ({ ...current, framing: manualFraming(current.framing) }))}
                    >
                      {t("framing.reframe")}
                    </Button>
                  </AlertDescription>
                </Alert>
              )}
              <Field label={t("framing.aspect")}>
                <ToggleGroup
                  type="single"
                  variant="outline"
                  aria-label={t("framing.aspect")}
                  className="w-full"
                  value={doc.framing.aspect}
                  onValueChange={(aspect) =>
                    aspect &&
                    update((d) => ({
                      ...d,
                      framing: {
                        ...d.framing,
                        aspect: aspect as EditDocument["framing"]["aspect"],
                      },
                    }))
                  }
                >
                  {(
                    [
                      ["vertical", "9:16"],
                      ["square", "1:1"],
                      ["original", t("framing.sourceRatio")],
                    ] as const
                  ).map(([value, ratio]) => (
                    <ToggleGroupItem
                      key={value}
                      value={value}
                      aria-label={t(`framing.aspects.${value}`)}
                      className="h-auto flex-1 flex-col gap-0.5 py-2"
                    >
                      <span className="text-sm font-semibold">{ratio}</span>
                      <span className="text-[11px] font-normal text-muted-foreground">
                        {t(`framing.aspects.${value}`)}
                      </span>
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
              </Field>
              <Field label={t("framing.fit")}>
                <ToggleGroup
                  type="single"
                  variant="outline"
                  aria-label={t("framing.fit")}
                  className="w-full"
                  value={doc.framing.fit}
                  onValueChange={(fit) =>
                    fit &&
                    update((d) => ({
                      ...d,
                      framing: {
                        ...d.framing,
                        fit: fit as EditDocument["framing"]["fit"],
                      },
                    }))
                  }
                >
                  {asset.hasLayout && <ToggleGroupItem value="auto" className="flex-1 text-xs">{t("framing.autoLayout")}</ToggleGroupItem>}
                  <ToggleGroupItem value="cover" className="flex-1 text-xs">
                    {t("framing.fill")}
                  </ToggleGroupItem>
                  <ToggleGroupItem value="contain" className="flex-1 text-xs">
                    {t("framing.contain")}
                  </ToggleGroupItem>
                </ToggleGroup>
              </Field>
            </Section>
            <Section title={t("framing.position")}>
              <Range
                label={t("framing.zoom")}
                min={1}
                max={3}
                step={0.01}
                value={doc.framing.zoom}
                unit="×"
                onChange={(zoom) =>
                  update(
                    (d) => ({ ...d, framing: { ...d.framing, zoom } }),
                    "zoom",
                  )
                }
              />
              <Range
                label={t("framing.horizontal")}
                min={0}
                max={100}
                value={doc.framing.x * 100}
                unit="%"
                disabled={!room.x}
                hint={!room.x && room.y ? noRoomHint : undefined}
                onChange={(x) =>
                  update(
                    (d) => ({ ...d, framing: { ...d.framing, x: x / 100 } }),
                    "position",
                  )
                }
              />
              <Range
                label={t("framing.vertical")}
                min={0}
                max={100}
                value={doc.framing.y * 100}
                unit="%"
                disabled={!room.y}
                hint={!room.y ? noRoomHint : undefined}
                onChange={(y) =>
                  update(
                    (d) => ({ ...d, framing: { ...d.framing, y: y / 100 } }),
                    "position",
                  )
                }
              />
              <Button
                size="sm"
                variant="outline"
                className="w-full"
                disabled={!room.x && !room.y && doc.framing.zoom === 1}
                onClick={() =>
                  update((d) => ({
                    ...d,
                    framing: { ...d.framing, x: 0.5, y: 0.5, zoom: 1 },
                  }))
                }
              >
                <AlignIcon />
                {t("framing.center")}
              </Button>
            </Section>
          </TabsContent>
          <TabsContent value="broll" className="p-4">
            <BRollPanel
              doc={doc}
              asset={asset}
              endpoint={endpoint}
              time={time}
              seek={seek}
              update={update}
              selected={brollId}
              select={selectBroll}
            />
          </TabsContent>
          <TabsContent value="audio" className="space-y-6 p-4">
            <Section
              title={t("audioPanel.title")}
              description={t("audioPanel.description")}
            >
              {!asset.hasAudio && (
                <Alert>
                  <InfoIcon />
                  <AlertDescription>
                    {t("audioPanel.noTrack")}
                  </AlertDescription>
                </Alert>
              )}
              <Range
                label={t("audioPanel.volume")}
                value={doc.volume * 100}
                min={0}
                max={200}
                unit="%"
                onChange={(volume) =>
                  update((d) => ({ ...d, volume: volume / 100 }), "volume")
                }
              />
              <SwitchRow
                id="mute-export"
                label={t("audioPanel.mute")}
                checked={doc.muted}
                onChange={(muted) => update((d) => ({ ...d, muted }))}
              />
              {doc.volume > 1 && (
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {t("audioPanel.boostWarning")}
                </p>
              )}
            </Section>
          </TabsContent>
          <TabsContent value="effects" className="space-y-6 p-4">
            <Section title={tHome("logo.title")} description={tHome("logo.studioHint")}>
              <div data-tour="studio-logo" className="space-y-4">
                <LogoControls logo={doc.logo ?? null} taskId={taskId} onChange={(logo, group) => update((d) => ({ ...d, logo }), group)} />
                {doc.logo && applyLogoToAll && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="w-full"
                    disabled={applying}
                    onClick={async () => {
                      if (!doc.logo) return;
                      setApplying(true);
                      try {
                        await applyLogoToAll(doc.logo);
                      } finally {
                        setApplying(false);
                      }
                    }}
                  >
                    {applying ? t("captions.applying") : tHome("logo.applyAll")}
                  </Button>
                )}
              </div>
            </Section>
            <Section
              title={t("effects.title")}
              description={t("effects.description")}
              action={
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2 text-xs"
                  onClick={() =>
                    update((d) => ({ ...d, effects: { ...DEFAULT_EFFECTS } }))
                  }
                >
                  <RestartIcon />
                  {t("effects.reset")}
                </Button>
              }
            >
              {(
                [
                  ["brightness", 40, 180, 1],
                  ["contrast", 40, 180, 1],
                  ["saturation", 0, 220, 1],
                  ["blur", 0, 8, 0.1],
                  ["hue", -180, 180, 1],
                ] as const
              ).map(([key, min, max, step]) => (
                <Range
                  key={key}
                  label={t(`effects.${key}`)}
                  value={doc.effects[key]}
                  min={min}
                  max={max}
                  step={step}
                  onChange={(value) =>
                    update(
                      (d) => ({
                        ...d,
                        effects: { ...d.effects, [key]: value },
                      }),
                      key,
                    )
                  }
                />
              ))}
            </Section>
            {fxAvailable && (
              <FxLookControls doc={doc} update={update} editor={fxEditor} grades={editStyles?.enabled ? editStyles.grades : undefined} showError />
            )}
          </TabsContent>
          {fxAvailable && (
            <TabsContent value="edits" className="p-4">
              <FxPanel
                doc={doc}
                asset={asset}
                update={update}
                seek={seek}
                editor={fxEditor}
                info={editStyles}
                cueId={fxCueId}
                selectCue={selectFxCue}
                onAnalysisReady={onFxAnalysisReady}
              />
            </TabsContent>
          )}
        </div>
      </Tabs>
    </Panel>
  );
}, areInspectorPropsEqual);
