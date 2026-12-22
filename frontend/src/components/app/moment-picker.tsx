"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { ArrowLeft, ArrowRight, Check, ChevronDown, ChevronUp, Loader2, Plus, Search, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { createTraceId } from "@/lib/trace-fetch";
import {
  availableCuts, clockText, parseClock, rangeIssue, transcriptFinder, sentenceEdge,
  type MomentJob, type MomentSource, type Interval,
} from "@/lib/source-moments";

type Seed = { start_time?: string; end_time?: string };
type MomentError = "loadError" | "expired" | "createError" | "renderError";
type Props = {
  taskId: string;
  seed: Seed | null;
  initialJob?: MomentJob | null;
  shared: boolean;
  close: () => void;
  created: (id: string) => void;
};
const pageSize = 180;

export function MomentPicker({ taskId, seed, initialJob, shared, close, created }: Props) {
  const t = useTranslations("task.moment");
  const [catalog, setCatalog] = useState<{ source: MomentSource; refresh: number }>();
  const [job, setJob] = useState<MomentJob | undefined>(initialJob ?? undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MomentError>();
  const [disconnected, setDisconnected] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [ready, setReady] = useState("");
  const callbacks = useRef({ created, close });
  useEffect(() => { callbacks.current = { created, close }; });
  const path = `/api/tasks/${taskId}/moments`;
  const running = job?.status === "queued" || job?.status === "rendering";
  const pending = useRef<{ id: string; start: number; end: number } | null>(null);
  const source = catalog?.source;
  const needsSource = catalog?.refresh !== refresh;
  const needsReload = error === "loadError" || error === "expired";

  useEffect(() => {
    if (!seed) {
      setCatalog(undefined);
      setError(undefined);
      return;
    }
    if (job || !needsSource) return;
    const controller = new AbortController();
    fetch(path, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        if (!response.ok) throw new Error();
        const data: MomentSource = await response.json();
        if (controller.signal.aborted) return;
        setCatalog({ source: data, refresh });
        setError(undefined);
        if (data.active) setJob(data.active);
      }).catch(() => { if (!controller.signal.aborted) setError("loadError"); });
    return () => controller.abort();
  }, [seed, path, refresh, needsSource, job]);

  useEffect(() => {
    if (!job) return;
    if (job.status === "completed" && job.clip_id) {
      setReady(job.clip_id);
      callbacks.current.close();
      callbacks.current.created(job.clip_id);
      setJob(undefined);
      pending.current = null;
      return;
    }
    if (!running) {
      const reason = job.error === "footage_unavailable" ? "expired" : "renderError";
      toast.error(t(reason));
      setError(reason);
      setJob(undefined);
      pending.current = null;
      return;
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;
    const poll = async () => {
      try {
        const response = await fetch(path + "/" + job.id, { cache: "no-store", signal: controller.signal });
        if (response.status === 404 || response.status === 403) {
          setJob({ ...job, status: "failed" });
          return;
        }
        if (!response.ok) throw new Error();
        const next = await response.json();
        if (!controller.signal.aborted) {
          setDisconnected(false);
          setJob(next);
        }
      } catch {
        if (controller.signal.aborted) return;
        setDisconnected(true);
        timer = setTimeout(poll, Math.min(15_000, 2000 * ++failures));
      }
    };
    timer = setTimeout(poll, 1800);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [job, running, path, t]);

  const submit = async (start: number, end: number) => {
    if (busy || job || needsSource || needsReload) return;
    if (pending.current?.start !== start || pending.current?.end !== end) {
      pending.current = { id: createTraceId(), start, end };
    }
    setBusy(true);
    setError(undefined);
    setDisconnected(false);
    setReady("");
    try {
      const response = await fetch(path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start, end, request_id: pending.current.id }),
      });
      if (!response.ok) {
        if (response.status === 429) setRefresh(value => value + 1);
        else setError(response.status === 409 ? "expired" : "createError");
        return;
      }
      setJob(await response.json());
    } catch {
      setError("createError");
    } finally { setBusy(false); }
  };

  const status = running && job ? (
    <p role="status" className="flex items-center gap-2 text-sm">
      <Loader2 className="size-4 animate-spin" />
      {disconnected ? t("reconnecting") : t("creating", { progress: job.progress })}
    </p>
  ) : null;

  return (
    <>
      {!seed && (status || ready) && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border bg-muted/25 px-3 py-2 text-sm">
          {status || <>
            <Check className="size-4" />{t("created")}
            <Button variant="outline" size="sm" asChild><Link href={`/tasks/${taskId}/edit?clip=${ready}`}>{t("edit")}</Link></Button>
            <Button className="ml-auto" variant="ghost" size="icon-sm" onClick={() => setReady("")} aria-label={t("dismiss")}><X /></Button>
          </>}
        </div>
      )}
      <Dialog open={!!seed} onOpenChange={open => { if (!open && !busy) close(); }}>
        <DialogContent className="flex max-h-[94dvh] max-w-3xl flex-col gap-3 overflow-y-auto p-4 sm:p-6 data-[state=closed]:animate-none">
          <div className="pr-8">
            <DialogTitle>{t(seed?.start_time ? "fromClip" : "title")}</DialogTitle>
            <DialogDescription className="mt-1 text-sm">{running ? t("background") : t("hint")}</DialogDescription>
          </div>
          {error && (
            <div role="alert" className="flex items-center gap-2 text-sm text-destructive">
              {t(error)}
              {needsReload && <Button size="sm" variant="outline" onClick={() => {
                setError(undefined);
                setRefresh(value => value + 1);
              }}>{t("refresh")}</Button>}
            </div>
          )}
          {status && (
            <div className="flex flex-wrap items-center justify-between gap-3">
              {status}<Button variant="outline" onClick={close}>{t("close")}</Button>
            </div>
          )}
          {/* Keep the search and exact time inputs mounted for a retry. */}
          {source && seed && (
            <div className={status ? "hidden" : "contents"}>
              <MomentSelection source={source} seed={seed} submit={submit}
                busy={busy || (needsSource && !error)} disabled={needsReload} retry={!!error && !needsReload} shared={shared} />
            </div>
          )}
          {!source && !status && !error && <Loader2 role="status" className="mx-auto my-10 size-6 animate-spin" />}
        </DialogContent>
      </Dialog>
    </>
  );
}

function MomentSelection({ source, seed, submit, busy, disabled, retry, shared }: {
  source: MomentSource;
  seed: Seed;
  busy: boolean;
  disabled: boolean;
  retry: boolean;
  shared: boolean;
  submit: (start: number, end: number) => void;
}) {
  const t = useTranslations("task.moment");
  const { words, available } = source;
  const [query, setQuery] = useState("");
  const [match, setMatch] = useState(0);
  const search = useMemo(() => transcriptFinder(words, source.transcript), [words, source.transcript]);
  const matches = useMemo(() => search(query), [search, query]);
  const found = matches[match];
  const earliest = available[0]?.[0] ?? 0;
  const [from, setFrom] = useState(seed.start_time || clockText(earliest));
  const [to, setTo] = useState(seed.end_time || clockText(Math.min(earliest + 30, available[0]?.[1] ?? source.duration)));
  const start = parseClock(from);
  const end = parseClock(to);
  const issue = rangeIssue(source, start, end);
  const alternatives = issue === "unavailable" ? availableCuts(source, start, end) : [];
  const before = sentenceEdge(words, "start", start);
  const after = sentenceEdge(words, "end", end);
  const [anchor, setAnchor] = useState<number | null>(null);
  const [page, setPage] = useState(() => Math.max(0, Math.floor(words.findIndex(w => w.end > start) / pageSize)));
  const pages = Math.ceil(words.length / pageSize);
  const list = useRef<HTMLDivElement>(null);
  const drag = useRef<{ start: number; end: number; pointer: number } | null>(null);
  const ignoreClick = useRef(false);

  const reveal = useCallback((index: number) => {
    setPage(Math.max(0, Math.floor(index / pageSize)));
    requestAnimationFrame(() => list.current?.querySelector(`[data-word="${index}"]`)
      ?.scrollIntoView?.({ block: "center" }));
  }, []);
  useEffect(() => {
    if (!found) return;
    if (words.length) reveal(found[0]);
    else list.current?.querySelector("mark")?.scrollIntoView?.({ block: "center" });
  }, [found, reveal, words.length]);
  useEffect(() => {
    const index = words.findIndex(w => w.end > parseClock(seed.start_time || "0"));
    if (index > 0) reveal(index);
  }, [words, seed, reveal]);

  function range(a: number, b: number) {
    setFrom(clockText(a));
    setTo(clockText(b));
    setAnchor(null);
  }
  function select(a: number, b: number) {
    range(words[Math.min(a, b)].start, words[Math.max(a, b)].end);
  }
  function choose(index: number) {
    if (ignoreClick.current) {
      ignoreClick.current = false;
      return;
    }
    const selection = window.getSelection();
    if (selection && !selection.isCollapsed && list.current) {
      const selected = (node: Node | null) => {
        const mark = (node instanceof Element ? node : node?.parentElement)?.closest<HTMLElement>("[data-word]");
        return mark && list.current?.contains(mark) ? Number(mark.dataset.word) : null;
      };
      const first = selected(selection.anchorNode);
      const last = selected(selection.focusNode);
      selection.removeAllRanges();
      if (first !== null && last !== null && first !== last) {
        select(first, last);
        return;
      }
    }
    if (anchor === null) {
      select(index, index);
      setAnchor(index);
    } else {
      select(anchor, index);
    }
  }

  return (
    <>
      {(!!words.length || !!source.transcript) && (
        <div className="flex items-center gap-1">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input autoFocus type="search" aria-label={t("search")} placeholder={t("search")} className="ph-mask pl-9"
              value={query} onChange={e => { setQuery(e.target.value); setMatch(0); }}
              onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing && matches.length) { e.preventDefault(); setMatch((match + 1) % matches.length); } }} />
          </div>
          {query.trim() && <>
            <span role="status" className="text-xs tabular-nums text-muted-foreground">{matches.length ? (match + 1) + " / " + matches.length : t("none")}</span>
            {([-1, 1] as const).map(direction => (
              <Button key={direction} size="icon-sm" variant="ghost" disabled={!matches.length}
                aria-label={t(direction < 0 ? "prevMatch" : "nextMatch")}
                onClick={() => setMatch((match + direction + matches.length) % matches.length)}>
                {direction < 0 ? <ChevronUp /> : <ChevronDown />}
              </Button>
            ))}
          </>}
        </div>
      )}
      {!!words.length && <>
        {found && <Button className="self-start" size="sm" variant="secondary" onClick={() => select(...found)}>
          {t("useMatch", { time: clockText(words[found[0]].start) })}
        </Button>}
        <div ref={list} className="ph-no-capture ph-mask min-h-28 flex-1 overflow-y-auto rounded-lg border p-3 text-sm leading-7 sm:min-h-44" style={{ maxHeight: "38dvh" }}>
          {words.slice(page * pageSize, (page + 1) * pageSize).map((word, offset) => {
            const i = page * pageSize + offset;
            const active = word.end > start && word.start < end;
            return (
              <span key={i}>
                {offset % 24 === 0 && <span aria-hidden className={cn("mr-2 inline-block font-mono text-[11px] text-muted-foreground select-none", offset > 0 && "mt-2 before:block")}>
                  {clockText(word.start)}
                </span>}
                <button type="button" data-word={i} aria-pressed={active}
                  className={cn("cursor-text rounded px-0.5 text-left break-words select-text hover:bg-accent hover:text-accent-foreground",
                    active && "bg-primary/15", anchor === i && "ring-1 ring-primary",
                    found && i >= found[0] && i <= found[1] && "bg-amber-200 text-stone-950")}
                  onPointerDown={event => {
                    ignoreClick.current = false;
                    if (event.pointerType !== "mouse" || event.button !== 0) return;
                    event.preventDefault();
                    event.currentTarget.setPointerCapture(event.pointerId);
                    drag.current = { start: i, end: i, pointer: event.pointerId };
                  }}
                  onPointerMove={event => {
                    const active = drag.current;
                    if (!active || active.pointer !== event.pointerId) return;
                    const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-word]");
                    if (!target || !list.current?.contains(target)) return;
                    const last = Number(target.dataset.word);
                    if (last !== active.end) {
                      ignoreClick.current = true;
                      active.end = last;
                      select(active.start, last);
                    }
                  }}
                  onLostPointerCapture={() => { drag.current = null; }}
                  onClick={event => {
                    if (event.detail === 0) ignoreClick.current = false;
                    choose(i);
                  }}>{word.text}</button>{" "}
              </span>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" variant="outline" disabled={before === null} onClick={() => {
              if (before !== null) { range(before, end); reveal(words.findIndex(w => w.start >= before)); }
            }}><ArrowLeft />{t("before")}</Button>
            <Button size="sm" variant="outline" disabled={after === null} onClick={() => {
              if (after !== null) { range(start, after); reveal(words.findIndex(w => w.end >= after)); }
            }}>{t("after")}<ArrowRight /></Button>
          </div>
          {pages > 1 && <div className="flex items-center gap-1">
            <Button size="icon-sm" variant="ghost" disabled={!page} aria-label={t("previous")} onClick={() => reveal((page - 1) * pageSize)}><ArrowLeft /></Button>
            <span className="text-xs tabular-nums">{page + 1} / {pages}</span>
            <Button size="icon-sm" variant="ghost" disabled={page + 1 >= pages} aria-label={t("next")} onClick={() => reveal((page + 1) * pageSize)}><ArrowRight /></Button>
          </div>}
        </div>
      </>}
      {!words.length && (
        <div ref={list} className="ph-no-capture ph-mask max-h-44 overflow-y-auto text-sm text-muted-foreground">
          <p>{t("untimed")}</p>
          {source.transcript && <p className="mt-2 break-words whitespace-pre-line">{found ? <>
            {source.transcript.slice(0, found[0])}
            <mark className="rounded bg-amber-200 text-stone-950">{source.transcript.slice(...found)}</mark>
            {source.transcript.slice(found[1])}
          </> : source.transcript}</p>}
        </div>
      )}
      {available.length > 0 && !(available[0][0] === 0 && available[0][1] >= source.duration) && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">{t("available")}</summary>
          <div className="mt-1 flex max-h-24 flex-wrap gap-1 overflow-y-auto">
            {available.map(([a, b]: Interval) => (
              <Button key={a + "-" + b} variant="secondary" size="sm" className="h-7 text-xs"
                onClick={() => { range(a, Math.min(a + source.max_seconds, b)); reveal(words.findIndex(w => w.end > a)); }}>
                {clockText(a)} – {clockText(b)}
              </Button>
            ))}
          </div>
        </details>
      )}
      <div className="flex flex-wrap items-end justify-between gap-3 border-t pt-3">
        <div className="flex flex-1 items-end gap-2">
          {(["start", "end"] as const).map(edge => (
            <label key={edge} className="min-w-24 flex-1 space-y-1 text-xs font-medium">
              {t(edge)}
              <Input className="mt-1 font-mono" value={edge === "start" ? from : to} onChange={event => {
                setAnchor(null);
                (edge === "start" ? setFrom : setTo)(event.target.value);
              }} />
            </label>
          ))}
          <span className="pb-2 text-xs whitespace-nowrap tabular-nums text-muted-foreground">
            {issue !== "invalid" && clockText(end - start)}
          </span>
        </div>
        <Button disabled={busy || disabled || !!issue} onClick={() => submit(start, end)}>
          {busy ? <Loader2 className="animate-spin" /> : <Plus />}
          {t(retry ? "retry" : "create")}
        </Button>
      </div>
      {issue && <p role="status" className="text-sm text-amber-800 dark:text-amber-300">
        {t(!available.length ? "noSource" : issue, { min: source.min_seconds, max: source.max_seconds, duration: clockText(source.duration) })}
      </p>}
      {alternatives.length > 0 && (
        <div className="flex max-h-28 shrink-0 flex-wrap gap-1.5 overflow-y-auto">
          {alternatives.map(([a, b]) => (
            <Button key={a + "-" + b} variant="outline" size="sm" className="tabular-nums"
              onClick={() => { range(a, b); reveal(words.findIndex(w => w.end > a)); }}>
              {t("useCut", { start: clockText(a), end: clockText(b) })}
            </Button>
          ))}
        </div>
      )}
      {shared && <p className="text-xs text-muted-foreground">{t("shared")}</p>}
    </>
  );
}
