"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Highlighter, MoreHorizontal, Play, Plus, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { uid, type EditDocument, type CaptionWord } from "@/lib/editor/document";
import { FindReplace } from "./find-replace";
import { TimeInput } from "./time-input";
import { addedWord, replaceScript, retimeWord, transcriptWords } from "@/lib/editor/script";
import { cn } from "@/lib/utils";
import { editorMessage, Section } from "./studio-ui";

interface Props {
  doc: EditDocument;
  activeWordId: string | null;
  playhead: () => number;
  seek: (value: number) => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
}

export function CaptionText({ doc, activeWordId, playhead, seek, update }: Props) {
  const t = useTranslations("editor");
  const visibleWords = useMemo(() => transcriptWords(doc), [doc]);
  const [finding, setFinding] = useState(false);
  const [editing, setScript] = useState<{
    original: EditDocument;
    words: EditDocument["words"];
    text: string;
  } | null>(null);
  // A timeline change or undo supersedes the textarea. Never reapply an old
  // script over newer words, or generate fresh IDs when closing the field.
  const script = editing?.words === doc.words && editing.original.segments === doc.segments ? editing : null;
  return (
    <>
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
      <label className="flex items-center justify-between gap-3 text-sm font-medium">
        {t("captions.show")}
        <Switch checked={doc.captions.enabled}
          onCheckedChange={enabled => update(d => ({ ...d, captions: { ...d.captions, enabled } }))} />
      </label>
      <Section
        title={
          <>
            {t("captions.transcript")}{" "}
            <span className="font-normal text-muted-foreground">
              · {t("captions.wordCount", { count: visibleWords.length })}
            </span>
          </>
        }
        description={t("captions.transcriptDescription")}
      >
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-xs"
            onClick={() => { setFinding(false); setScript(script ? null : {
              original: doc,
              words: doc.words,
              text: visibleWords.map(w => w.text).join(" "),
            }); }}
          >
            {!script ? t("captions.editScript") : t("captions.closeScript")}
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="icon-sm" variant="ghost" className="size-7" aria-label={t("captions.more")} title={t("captions.more")}>
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <DropdownMenuItem onSelect={() => { setFinding(!finding); setScript(null); }}>
                <Search />{t(finding ? "captions.closeFind" : "library.title")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        {finding && <FindReplace doc={doc} seek={seek} update={update} />}
        {script ? (
          <div className="space-y-2 rounded-lg border bg-muted/40 p-3">
            <Textarea
              className="min-h-24 bg-background text-sm"
              aria-label={t("captions.scriptAria")}
              value={script.text}
              onChange={event => {
                const text = event.target.value;
                try {
                  const words = replaceScript(script.original, text);
                  const changed = JSON.stringify(words) !== JSON.stringify(doc.words);
                  setScript({ original: script.original, text, words: changed ? words : doc.words });
                  if (changed) update(d => ({ ...d, words }), "script");
                } catch (error) {
                  toast.error(editorMessage(t, (error as Error).message));
                }
              }}
            />
            <p className="text-xs text-muted-foreground">{t("captions.scriptHint")}</p>
          </div>
        ) : (
          <>
            <TranscriptWordList words={visibleWords} activeWordId={activeWordId} seek={seek} update={update} />
            <Button
              size="sm"
              variant="outline"
              className="w-full"
              onClick={() =>
                update((d) => ({
                  ...d,
                  words: [
                    ...d.words,
                    {
                      id: uid(),
                      text: t("captions.newWord"),
                      ...addedWord(d, playhead()),
                      highlight: false,
                    },
                  ].sort((a, b) => a.start - b.start),
                }))
              }
            >
              <Plus />
              {t("captions.addWord")}
            </Button>
          </>
        )}
      </Section>
    </>
  );
}

const VIRTUALIZE_WORDS_THRESHOLD = 40;
const WORD_ROW_STRIDE = 40;
const WORD_OVERSCAN = 3;

const TranscriptWordRow = memo(function TranscriptWordRow({
  word,
  index,
  totalWords,
  isCurrent,
  showTiming,
  virtualized,
  onSeek,
  onChangeText,
  onToggleHighlight,
  onDelete,
  onTiming,
  onFocusWord,
  onBlurWord,
}: {
  word: CaptionWord;
  index: number;
  totalWords: number;
  isCurrent: boolean;
  /** One word at a time shows its start and end: the one being edited, else the one being spoken. */
  showTiming: boolean;
  virtualized: boolean;
  onSeek: (start: number) => void;
  onChangeText: (wordId: string, text: string) => void;
  onToggleHighlight: (wordId: string) => void;
  onDelete: (wordId: string) => void;
  onTiming: (wordId: string, edge: "start" | "end", value: number) => void;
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
      style={virtualized ? { position: "absolute", top: index * WORD_ROW_STRIDE, left: 0, right: 0, height: 36 } : undefined}
      className={cn(
        "group grid grid-cols-[28px_minmax(0,1fr)_auto_auto] items-center gap-x-1 rounded-md py-1 pr-1 transition-colors hover:bg-accent/60",
        virtualized && "box-border",
        isCurrent && "bg-accent",
      )}
    >
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("captions.seekWord", { n: index + 1 })}
        title={t("captions.seekWordTitle")}
        onClick={() => onSeek(word.start)}
        className="size-7 text-muted-foreground"
      >
        <Play className="size-3" />
      </Button>
      <input
        className="h-7 min-w-0 rounded-sm bg-transparent px-1.5 text-sm outline-none focus:bg-background focus:ring-2 focus:ring-ring/50"
        aria-label={t("captions.word", { n: index + 1 })}
        maxLength={120}
        value={word.text}
        onChange={(e) => onChangeText(word.id, e.target.value)}
      />
      {showTiming && <div className="flex items-center gap-0.5 text-[11px] text-muted-foreground tabular-nums">
        {(["start", "end"] as const).map(edge => (
          <span className="flex items-center gap-0.5" key={edge}>
            {edge === "end" && <span aria-hidden>→</span>}
            <TimeInput
              aria-label={t(edge === "start" ? "captions.wordStart" : "captions.wordEnd", { n: index + 1 })}
              className={cn(edge === "start" && "text-right", "h-6 w-11 [appearance:textfield] rounded-sm border-none bg-transparent px-1 text-[11px] shadow-none hover:bg-background focus:bg-background md:text-[11px] dark:bg-transparent [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none")}
              type="number"
              min={edge === "start" ? 0 : word.start + 0.01}
              max={edge === "start" ? word.end - 0.01 : undefined}
              step="0.01"
              seconds={word[edge]}
              commit={value => onTiming(word.id, edge, value)}
            />
          </span>
        ))}
      </div>}
      <span className="col-start-4 flex items-center">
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
          <Highlighter className="size-3.5" />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("captions.deleteWord", { n: index + 1 })}
          className="size-7 text-muted-foreground hover:text-destructive"
          onClick={() => onDelete(word.id)}
        >
          <Trash2 className="size-3.5" />
        </Button>
      </span>
    </li>
  );
});

const TranscriptWordList = memo(function TranscriptWordList({
  words,
  activeWordId,
  seek,
  update,
}: {
  words: CaptionWord[];
  activeWordId: string | null;
  seek: (value: number) => void;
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

  const handleTiming = useCallback((wordId: string, edge: "start" | "end", value: number) => {
    update(d => retimeWord(d, wordId, edge, value), `timing-${wordId}`);
  }, [update]);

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
    return (
      <TranscriptWordRow
        key={word.id}
        word={word}
        index={i}
        totalWords={words.length}
        isCurrent={word.id === activeWordId}
        showTiming={word.id === (focusedWordId ?? activeWordId)}
        virtualized={virtualized}
        onSeek={seek}
        onChangeText={handleChangeText}
        onToggleHighlight={handleToggleHighlight}
        onDelete={handleDelete}
        onTiming={handleTiming}
        onFocusWord={handleFocusWord}
        onBlurWord={handleBlurWord}
      />
    );
  });

  return (
    <div
      ref={scrollRef}
      onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
      className="max-h-72 overflow-y-auto rounded-lg border p-1"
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
