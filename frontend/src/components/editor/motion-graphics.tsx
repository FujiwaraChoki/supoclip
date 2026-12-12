"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  ChevronDown, Hash, ListOrdered, Loader2, MessageSquareText, Sparkles, Trash2, TrendingUp, ZoomIn,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { clamp, locate, timecode, type EditDocument, type MotionGraphic } from "@/lib/editor/document";
import { mappedMotionGraphics } from "@/lib/editor/motion-graphics";
import { cn } from "@/lib/utils";
import { Field, Section } from "./studio-ui";
import { editorRequest } from "./use-editor";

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

// Jump past the entrance animation. A trim may leave only part of the graphic visible.
function previewTime(doc: EditDocument, graphic: MotionGraphic) {
  const [cue] = mappedMotionGraphics({ ...doc, motionGraphics: [graphic] });
  return cue ? locate(doc, (cue.start + cue.end) / 2).source : null;
}

export function MotionGraphics({ doc, endpoint, basis, duration, time, seek, update }: Props) {
  const t = useTranslations("editor.motion");
  const [selected, setSelected] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const request = useRef<AbortController | null>(null);
  const graphics = [...(doc.motionGraphics ?? [])].sort((a, b) => a.start - b.start);
  const visible = new Set(mappedMotionGraphics(doc).map(g => g.id));
  const hasWords = doc.words.some(word => word.text.trim());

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
      description={hasWords ? t("description") : t("noWords")}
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
                        {visible.has(id) ? `${timecode(start)} – ${timecode(end)}` : t("trimmed")}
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
                    <div className="grid grid-cols-2 gap-2">
                      {(["start", "end"] as const).map(edge => (
                        <Field key={edge} label={t(edge)} htmlFor={`motion-${edge}`}>
                          <GraphicTime
                            id={`motion-${edge}`}
                            value={graphic[edge]}
                            min={edge === "start" ? graphics[index - 1]?.end ?? 0 : start + MIN_DURATION}
                            max={edge === "start" ? end - MIN_DURATION : graphics[index + 1]?.start ?? duration}
                            commit={value => {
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

function GraphicTime({ id, value, min, max, commit }: {
  id: string; value: number; min: number; max: number; commit: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <Input
      id={id}
      type="number"
      className="h-8 tabular-nums"
      min={min}
      max={max}
      step="0.01"
      value={draft ?? Number(value.toFixed(2))}
      onChange={event => setDraft(event.target.value)}
      onBlur={() => {
        if (draft && Number.isFinite(Number(draft))) commit(clamp(Number(draft), min, max));
        setDraft(null);
      }}
      onKeyDown={event => {
        if (event.key === "Enter") event.currentTarget.blur();
        if (event.key === "Escape") setDraft(null);
      }}
    />
  );
}
