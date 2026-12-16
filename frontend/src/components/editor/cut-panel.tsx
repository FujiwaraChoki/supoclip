"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { Crop, Scissors, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { canSplitSegment, editDuration, mappedWords, timecode, type EditDocument } from "@/lib/editor/document";
import { sentenceEdge } from "@/lib/source-moments";
import { cn } from "@/lib/utils";
import { Section } from "./studio-ui";

type Selection = { anchor: number; last?: number };

interface Props {
  doc: EditDocument;
  index: number;
  time: number;
  editTime: number;
  jump: (at: number) => void;
  cut: (range: { start: number; end: number }, mode: "keep" | "remove") => void;
  split: () => void;
  duration: number;
  extend: (edge: "start" | "end", at?: number) => void;
}

export function CutPanel({ doc, index, time, editTime, jump, cut, split, duration, extend }: Props) {
  const t = useTranslations("editor");
  const [selection, setSelection] = useState<Selection | null>(null);
  useEffect(() => setSelection(null), [doc.segments, doc.words]);
  // Select occurrences in playback order. A duplicated sentence may appear
  // twice, and a continuous split in the middle of a word still counts once.
  const words = mappedWords(doc);
  const a = selection?.anchor ?? -1;
  const b = selection?.last ?? a;
  const first = Math.min(a, b);
  const last = Math.max(a, b);
  const total = editDuration(doc);
  const lead = doc.segments[0].start;
  const tail = duration - doc.segments.at(-1)!.end;
  const ordered = [...doc.words].sort((a, b) => a.start - b.start);
  const previous = sentenceEdge(ordered, "start", lead);
  const next = sentenceEdge(ordered, "end", duration - tail);
  const start = words[first]?.start ?? 0;
  const end = Math.min(total, words[last]?.end ?? 0);
  const selected = end > start && !!words[first];
  const coversAll = start <= 1e-6 && end >= total - 1e-6;
  function choose(i: number) {
    jump(words[i].start);
    if (a === i && b === i) setSelection(null);
    else if (selection && selection.last === undefined) setSelection({ ...selection, last: i });
    else setSelection({ anchor: i });
  }
  return (
    <div className="space-y-6">
      {words.length > 0 && (
        <Section title={t("cut.title")} description={t("cut.hint")}>
          <div className="max-h-56 overflow-y-auto rounded-xl border p-2 text-sm leading-7">
            {words.map((word, i) => (
              <button
                key={i}
                type="button"
                aria-pressed={i >= first && i <= last}
                onClick={() => choose(i)}
                className={cn(
                  "max-w-full rounded px-1 text-left break-words hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring",
                  editTime >= word.start && editTime < word.end && "bg-muted underline decoration-2 underline-offset-4",
                  i >= first && i <= last && "bg-primary text-primary-foreground hover:bg-primary/90",
                )}
              >{word.text}</button>
            ))}
          </div>
          {selected && (
            <div className="flex items-center justify-between gap-1">
              <span className="text-xs tabular-nums text-muted-foreground" role="status">
                {timecode(start)} – {timecode(end)}
              </span>
              <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setSelection(null)}>
                <X />{t("timeline.clearRange")}
              </Button>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <Button className="flex-1" size="sm" disabled={!selected || coversAll}
              onClick={() => cut({ start, end }, "remove")}>
              <Trash2 />{t("cut.remove")}
            </Button>
            <Button className="flex-1" size="sm" variant="outline" disabled={!selected || coversAll}
              onClick={() => cut({ start, end }, "keep")}>
              <Crop />{t("cut.keep")}
            </Button>
          </div>
        </Section>
      )}
      {(lead >= .01 || tail >= .01) && (
        <Section title={t("cut.extend")} description={t("cut.extraHint")}>
          <div className="flex flex-wrap gap-2">
            {lead >= .01 && (
              <Button size="sm" className="flex-1" variant="outline" onClick={() => extend("start")}>
                {t("cut.earlier", { seconds: Number(Math.min(1, lead).toFixed(2)) })}
              </Button>
            )}
            {tail >= .01 && (
              <Button size="sm" className="flex-1" variant="outline" onClick={() => extend("end")}>
                {t("cut.later", { seconds: Number(Math.min(1, tail).toFixed(2)) })}
              </Button>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {lead >= .01 && previous !== null && previous >= 0 && (
              <Button size="sm" variant="outline" className="flex-1" onClick={() => extend("start", previous)}>
                {t("cut.previousSentence")}
              </Button>
            )}
            {tail >= .01 && next !== null && next <= duration && (
              <Button size="sm" variant="outline" className="flex-1" onClick={() => extend("end", next)}>
                {t("cut.nextSentence")}
              </Button>
            )}
          </div>
        </Section>
      )}
      <Section title={t("cut.atPlayhead")} description={t("cut.playheadHint")}>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" className="flex-1" variant="outline" disabled={editTime < 0.001 || total - editTime < 0.04}
            onClick={() => cut({ start: editTime, end: total }, "keep")}>
            {t("cut.start")}
          </Button>
          <Button size="sm" className="flex-1" variant="outline" disabled={editTime < 0.04 || total - editTime <= 0.001001}
            onClick={() => cut({ start: 0, end: editTime }, "keep")}>
            {t("cut.end")}
          </Button>
          <Button className="w-full" variant="outline" size="sm" onClick={split} disabled={!canSplitSegment(doc, index, time)}>
            <Scissors />{t("timeline.split")}
          </Button>
        </div>
      </Section>
    </div>
  );
}
