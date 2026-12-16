"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  ChevronDown, Hash, ListOrdered, Loader2, MessageSquareText, Sparkles, Trash2, TrendingUp, ZoomIn,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { clamp, locate, mappedWords, sequence, sourceAtTrackTime, timecode, type EditDocument, type MotionGraphic } from "@/lib/editor/document";
import { mappedMotionGraphics } from "@/lib/editor/motion-graphics";
import { cn } from "@/lib/utils";
import { Field, Section } from "./studio-ui";
import { editorRequest } from "./use-editor";
import { TimeInput } from "./time-input";

interface Props {
  doc: EditDocument;
  endpoint: string;
  basis: string;
  duration: number;
  time: number;
  seek: (value: number, end?: number) => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
}

const icons = { counter: Hash, trend: TrendingUp, list: ListOrdered, callout: MessageSquareText, zoom: ZoomIn };
const MIN_DURATION = 0.2;
const EPSILON = 1e-6;

// Keep an edit inside the current run of forward-moving footage. Crossing
// a backwards cut would change which occurrence the user is editing.
function sourceEdge(doc: EditDocument, bounds: { start: number; end: number }, edge: "start" | "end", seconds: number) {
  const shots = sequence(doc);
  let left = 0, right = shots.at(-1)?.end ?? 0;
  for (const [i, shot] of shots.entries()) {
    if (i && shot.segment.start < shots[i - 1].segment.end - EPSILON) {
      if (shot.start <= bounds.start + EPSILON) left = shot.start;
      if (shot.start >= bounds.end - EPSILON) {
        right = shot.start;
        break;
      }
    }
  }
  const target = edge === "start"
    ? clamp(seconds, left, bounds.end - MIN_DURATION)
    : clamp(seconds, bounds.start + MIN_DURATION, right);
  // Snap decimal input to the exact cut before choosing the edge's shot.
  const cut = shots.find(shot => Math.abs(shot.start - target) < EPSILON);
  return sourceAtTrackTime(doc, cut?.start ?? target, edge).source;
}

// Jump past the entrance animation. A trim may leave only part of the graphic visible.
function previewTime(doc: EditDocument, graphic: MotionGraphic) {
  const [cue] = mappedMotionGraphics({ ...doc, motionGraphics: [graphic] });
  return cue ? locate(doc, (cue.start + cue.end) / 2).source : null;
}

// An in-order cut can leave several adjoining pieces of one graphic.
// A repeated or reordered shot has no single editable playback interval.
function playbackBounds(doc: EditDocument, pieces: MotionGraphic[]) {
  if (!pieces.length) return null;
  for (let i = 1; i < pieces.length; i++) {
    const before = pieces[i - 1].end, after = pieces[i].start;
    if (after - before > EPSILON ||
        sourceAtTrackTime(doc, after + EPSILON, "start").source < sourceAtTrackTime(doc, before - EPSILON, "end").source) return null;
  }
  return { start: pieces[0].start, end: pieces[pieces.length - 1].end };
}

function timingLabel({ start, end }: Pick<MotionGraphic, "start" | "end">) {
  return timecode(start) + " – " + timecode(end);
}

export function MotionGraphics({ doc, endpoint, basis, duration, time, seek, update }: Props) {
  const t = useTranslations("editor.motion");
  const [selected, setSelected] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const request = useRef<AbortController | null>(null);
  const graphics = [...(doc.motionGraphics ?? [])].sort((a, b) => a.start - b.start);
  const visible = mappedMotionGraphics(doc);
  const hasWords = mappedWords(doc).length > 0;

  useEffect(() => () => request.current?.abort(), []);

  function select(graphic: MotionGraphic) {
    setSelected(graphic.id);
    const target = previewTime(doc, graphic);
    if (target !== null) seek(target);
  }

  async function generate() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    setMessage("");
    try {
      const { motionGraphics } = await editorRequest<{ motionGraphics: MotionGraphic[] }>(
        `${endpoint}/motion-graphics`, "POST", { basis, document: doc }, controller.signal,
      );
      if (controller.signal.aborted) return;
      if (!motionGraphics.length) {
        setMessage(t("empty"));
        return;
      }
      let applied = false;
      update(current => {
        // Check the latest undo history, even if React hasn't rendered it yet.
        if (current !== doc) return current;
        applied = true;
        return { ...current, motionGraphics };
      });
      if (applied) select(motionGraphics[0]);
      else setMessage(t("changed"));
    } catch {
      if (!controller.signal.aborted) setMessage(t("failed"));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setPending(false);
    }
  }

  function change(id: string, values: Partial<MotionGraphic>, group?: string) {
    update(current => ({
      ...current,
      motionGraphics: current.motionGraphics?.map(g => g.id === id ? { ...g, ...values } : g),
    }), group);
  }

  function remove(id?: string) {
    update(current => ({
      ...current,
      motionGraphics: id ? current.motionGraphics?.filter(g => g.id !== id) : [],
    }));
    if (!id || selected === id) setSelected(null);
    setMessage("");
  }

  return (
    <Section
      title={t("title")}
      description={hasWords ? t("description") : [doc.words.length ? t("cutWords") : t("noWords"), graphics.length ? t("description") : ""].join(" ").trim()}
      className="space-y-3 border-b pb-5"
    >
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" className="flex-1" disabled={pending || !hasWords} onClick={generate}>
          {pending ? <Loader2 className="animate-spin" /> : <Sparkles />}
          {t(pending ? "generating" : graphics.length ? "regenerate" : "generate")}
        </Button>
        {graphics.length > 0 && (
          <Button size="sm" variant="ghost" className="text-xs hover:text-destructive" onClick={() => remove()}>
            {t("clear")}
          </Button>
        )}
      </div>
      {message && <p className="text-xs text-muted-foreground" role="status">{message}</p>}
      {graphics.length > 0 && (
        <ul className="space-y-1.5" aria-label={t("title")}>
          {graphics.map((graphic, index) => {
            const { id, start, end, kind, text } = graphic;
            const pieces = visible.filter(item => item.id === id);
            const bounds = playbackBounds(doc, pieces);
            const Icon = icons[kind];
            const open = selected === id;
            return (
              <li key={id} className={cn("rounded-lg border", open && "border-foreground/30")}>
                <div className="flex items-center gap-1 p-1">
                  <button
                    className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1 py-1.5 text-left text-xs outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
                    aria-expanded={open}
                    onClick={() => open ? setSelected(null) : select(graphic)}
                  >
                    <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-md bg-muted",
                      time >= start && time < end && "bg-primary text-primary-foreground")}>
                      <Icon className="size-4" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">{kind === "zoom" ? t("zoom") : text}</span>
                      <span className="block text-[11px] text-muted-foreground tabular-nums">
                        {bounds ? timingLabel(bounds) : pieces.map(timingLabel).join(" · ") || t("trimmed")}
                      </span>
                    </span>
                    <ChevronDown className={cn("size-3.5 shrink-0 text-muted-foreground", open && "rotate-180")} />
                  </button>
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("remove", { n: index + 1 })}
                    className="text-muted-foreground hover:text-destructive"
                    onClick={() => remove(id)}
                  >
                    <Trash2 className="size-3.5" />
                  </Button>
                </div>
                {open && (
                  <div className="space-y-2 px-3 pb-3">
                    {kind !== "zoom" && (
                      <Field label={t(kind)} htmlFor="motion-text">
                        <GraphicText value={text} change={text => change(id, { text }, `motion-text-${id}`)} />
                      </Field>
                    )}
                    {!bounds && pieces.length > 0 && <p className="text-xs text-muted-foreground">{t("sharedTiming")}</p>}
                    <div className="grid grid-cols-2 gap-2">
                      {(["start", "end"] as const).map(edge => (
                        <Field key={edge} label={t(edge)} htmlFor={`motion-${edge}`}>
                          <TimeInput
                            type="number"
                            step="0.01"
                            min={0}
                            className="h-8 tabular-nums"
                            id={`motion-${edge}`}
                            seconds={bounds?.[edge] ?? graphic[edge]}
                            commit={seconds => {
                              const source = bounds ? sourceEdge(doc, bounds, edge, seconds) : seconds;
                              const minimum = edge === "start" ? graphics[index - 1]?.end ?? 0 : start + MIN_DURATION;
                              const maximum = edge === "start" ? end - MIN_DURATION : graphics[index + 1]?.start ?? duration;
                              const value = clamp(source, minimum, maximum);
                              change(id, { [edge]: value });
                              select({ ...graphic, [edge]: value });
                            }}
                          />
                        </Field>
                      ))}
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

// Let the creator empty the field while typing without saving an invalid blank label.
function GraphicText({ value, change }: { value: string; change: (text: string) => void }) {
  const [blank, setBlank] = useState(false);
  return (
    <Input
      id="motion-text"
      className="h-8"
      maxLength={36}
      value={blank ? "" : value}
      onChange={event => {
        const text = event.target.value;
        setBlank(!text.trim());
        if (text.trim()) change(text);
      }}
      onBlur={() => setBlank(false)}
      onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }}
    />
  );
}
