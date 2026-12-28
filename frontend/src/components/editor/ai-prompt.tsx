"use client";
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { useFormatter, useTranslations } from "next-intl";
import Link from "next/link";
import { CloseIcon, LoadingIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { editDuration, remapCaptionTransforms, timecode, type AIEditUsage, type EditDocument } from "@/lib/editor/document";
import { trackEvent } from "@/lib/analytics";
import { ApiRequestError } from "@/lib/api-error";
import { cn } from "@/lib/utils";
import { editorRequest } from "./use-editor";

interface AIResult {
  status: "queued" | "running" | "completed" | "failed";
  summary?: string;
  notes?: string[];
  document?: EditDocument;
  changed?: boolean;
  length?: number;
  error?: string;
  usage?: AIEditUsage;
}

interface Props {
  endpoint: string;
  basis: string;
  initialUsage?: AIEditUsage;
  doc: EditDocument;
  /** Playhead on the source timeline, so "here" means something. */
  playhead?: number;
  /** Optional ref to read the current playhead without re-rendering on every playhead tick. */
  playheadRef?: React.RefObject<number>;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  undo: () => void;
}

const POLL_MS = 900;
const GIVE_UP_MS = 180_000;

/** Command field for AI edits, docked under the viewer. Edits arrive as one undoable change. */
export const AIPrompt = memo(function AIPrompt({ endpoint, basis, initialUsage, doc, playhead = 0, playheadRef, update, undo }: Props) {
  const t = useTranslations("editor");
  const [usage, setUsage] = useState(initialUsage);
  const [text, setText] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<(AIResult & { instruction: string; before: number }) | null>(null);
  const [pending, setPending] = useState<EditDocument | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const docRef = useRef(doc);
  docRef.current = doc;
  const cancelled = useRef(false);
  const active = useRef<AbortController | null>(null);

  useEffect(() => setUsage(initialUsage), [initialUsage, endpoint]);
  useEffect(() => {
    if (!usage) return;
    const controller = new AbortController();
    const refresh = async () => {
      try {
        const latest = await editorRequest<AIEditUsage>(`${endpoint}/ai`, "GET", undefined, controller.signal);
        if (!controller.signal.aborted) setUsage(latest);
      } catch { /* The server still enforces the limit when a refresh fails. */ }
    };
    window.addEventListener("focus", refresh);
    // Refresh at renewal even when the editor stays open. Cap browser timers
    // below their signed 32-bit maximum for a full month-long billing window.
    const reset = usage.resetsAt ? new Date(usage.resetsAt).getTime() : NaN;
    const delay = reset > Date.now() ? reset - Date.now() + 1000 : 60_000;
    const timer = Number.isFinite(reset) ? setTimeout(refresh, Math.min(2_147_000_000, delay)) : undefined;
    return () => {
      controller.abort();
      window.removeEventListener("focus", refresh);
      clearTimeout(timer);
    };
  }, [endpoint, usage]);

  useEffect(() => {
    const focus = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "j") {
        if (document.querySelector("[role=dialog]")) return;
        event.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", focus);
    return () => window.removeEventListener("keydown", focus);
  }, []);
  useEffect(() => {
    // Reset on mount: React's dev mode mounts, unmounts and mounts again.
    cancelled.current = false;
    return () => {
      cancelled.current = true;
      active.current?.abort();
    };
  }, []);
  // Undo is only offered while the AI's change is still the latest one.
  const canUndo = applied !== null && JSON.stringify(doc) === applied;

  const apply = useCallback(
    (next: EditDocument, expected?: string) => {
      let accepted = false;
      let appliedKey: string | null = null;
      update((current) => {
        const currentKey = JSON.stringify(current);
        if (expected !== undefined && currentKey !== expected) return current;
        accepted = true;
        const effective =
          next.words !== current.words || next.captions.wordsPerLine !== current.captions.wordsPerLine
            ? remapCaptionTransforms(current, next)
            : next;
        const effectiveKey = JSON.stringify(effective);
        appliedKey = effectiveKey !== currentKey ? effectiveKey : null;
        return next;
      });
      if (accepted) {
        setApplied(appliedKey);
        setPending(null);
      } else setPending(next);
    },
    [update],
  );

  const send = async () => {
    const instruction = text.trim();
    if (!instruction || active.current || usage?.allowed === false) return;
    const controller = new AbortController();
    active.current = controller;
    let timedOut = false;
    const deadline = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, GIVE_UP_MS);
    const sent = JSON.stringify(docRef.current);
    const before = editDuration(docRef.current);
    setResult(null);
    setPending(null);
    setApplied(null);
    setRunning(true);
    try {
      const { id, usage: nextUsage } = await editorRequest<{ id: string; usage?: AIEditUsage }>(`${endpoint}/ai`, "POST", {
        basis,
        document: docRef.current,
        instruction,
        playhead: playheadRef?.current ?? playhead,
      }, controller.signal);
      controller.signal.throwIfAborted();
      trackEvent("ai_edit_submitted", { outcome: "accepted" });
      if (nextUsage) setUsage(nextUsage);
      setText("");
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        controller.signal.throwIfAborted();
        const next = await editorRequest<AIResult>(`${endpoint}/ai/${id}`, "GET", undefined, controller.signal);
        controller.signal.throwIfAborted();
        if (next.usage) setUsage(next.usage);
        if (next.status === "completed" || next.status === "failed") {
          setResult({ ...next, instruction, before });
          if (next.status === "completed" && next.changed && next.document) {
            // Edits made while the AI worked are never silently overwritten.
            apply(next.document, sent);
          }
          break;
        }
      }
    } catch (e) {
      if (e instanceof ApiRequestError && e.code === "AI_EDIT_LIMIT_REACHED") {
        trackEvent("ai_edit_submitted", { outcome: "limit_reached" });
      }
      if (!cancelled.current && e instanceof ApiRequestError && e.code === "AI_EDIT_LIMIT_REACHED" && e.detail?.usage) {
        setUsage(e.detail.usage as unknown as AIEditUsage);
      }
      if (!cancelled.current) setResult({
        status: "failed",
        error: timedOut ? t("ai.timeout") : e instanceof Error ? e.message : t("ai.failed"),
        instruction,
        before,
      });
    } finally {
      clearTimeout(deadline);
      if (active.current === controller) active.current = null;
      if (!cancelled.current) setRunning(false);
    }
  };

  const lengthChanged =
    result?.status === "completed" &&
    result.changed &&
    typeof result.length === "number" &&
    Math.abs(result.length - result.before) > 0.05;

  return (
    <div className="px-3 pb-3 sm:px-4">
      <form
        data-tour="editor-ai"
        className="flex items-center gap-2 rounded-xl bg-stone-100 p-1 pl-3.5 transition-shadow focus-within:ring-2 focus-within:ring-ring/25 dark:bg-stone-900"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <input
          ref={input}
          value={text}
          disabled={running || usage?.allowed === false}
          maxLength={1000}
          aria-label={t("ai.label")}
          placeholder={running ? t("ai.working") : t("ai.placeholder")}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") e.currentTarget.blur();
          }}
          className="h-8 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground disabled:cursor-wait"
        />
        {!text && !running && (
          <Kbd className="max-sm:hidden">⌘J</Kbd>
        )}
        <Button type="submit" size="sm" className="h-8 rounded-lg px-3" disabled={!text.trim() || running || usage?.allowed === false}>
          {running && <LoadingIcon className="animate-spin" />}
          {t("ai.send")}
        </Button>
      </form>
      {usage && usage.limit !== null && <AIUsageLine usage={usage} limit={usage.limit} />}
      {result && (
        <div role="status" className="mt-2 flex max-h-32 items-start gap-2 overflow-y-auto px-1 text-xs [overflow-wrap:anywhere]">
          <div className="min-w-0 flex-1 space-y-0.5">
            <p className={cn(result.status === "failed" && "text-destructive")}>
              <span className="text-muted-foreground">“{result.instruction}” — </span>
              {result.status === "failed" ? result.error : result.summary}
              {lengthChanged && (
                <span className="text-muted-foreground tabular-nums">
                  {" "}
                  {t("ai.length", { duration: timecode(result.length!), was: timecode(result.before) })}
                </span>
              )}
            </p>
            {!!result.notes?.length && (
              <p className="text-muted-foreground">{result.notes.join(" · ")}</p>
            )}
            {pending && <p className="text-muted-foreground">{t("ai.editedMeanwhile")}</p>}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {pending && (
              <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={() => apply(pending)}>
                {t("ai.apply")}
              </Button>
            )}
            {canUndo && (
              <Button
                size="sm"
                variant="outline"
                className="h-6 px-2 text-xs"
                onClick={() => {
                  undo();
                  setApplied(null);
                }}
              >
                {t("ai.undo")}
              </Button>
            )}
            <Button
              size="icon-sm"
              variant="ghost"
              className="size-6"
              aria-label={t("ai.dismiss")}
              onClick={() => {
                setResult(null);
                setPending(null);
              }}
            >
              <CloseIcon />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
});

/** What is left this month, and where to go when nothing is. */
function AIUsageLine({ usage, limit }: { usage: AIEditUsage; limit: number }) {
  const t = useTranslations("editor");
  const format = useFormatter();
  // Team clips report the member's own limit next to the team's pool.
  const inTeam = usage.plan === "team" || usage.memberLimit !== undefined;
  const memberLimit = usage.memberLimit ?? null;
  // An admin's limit for this member: no plan lifts it, so no link is offered.
  const memberBlocked = limit > 0 && memberLimit !== null && (memberLimit === 0 || usage.memberLimitReached === true);
  const poolRemaining = usage.remaining ?? 0;
  const memberRemaining = memberLimit === null ? null : usage.memberRemaining ?? 0;
  // Whichever runs out first is what this person can still use.
  const memberBinds = memberRemaining !== null && memberRemaining < poolRemaining;

  return (
    <div className="mt-1.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1 text-xs text-muted-foreground" aria-live="polite">
      <span>
        {memberBlocked
          ? memberLimit === 0
            ? t("ai.memberPaused")
            : t("ai.memberLimitReached", { limit: memberLimit })
          : limit === 0
            ? inTeam ? t("ai.teamPlanRequired") : t("ai.subscriptionRequired")
            : memberBinds
              ? t("ai.remaining", { remaining: memberRemaining, limit: memberLimit ?? 0 })
              : t("ai.remaining", { remaining: poolRemaining, limit })}
        {limit > 0 && memberLimit !== 0 && usage.resetsAt && (
          <> {t("ai.resets", { date: format.dateTime(new Date(usage.resetsAt), { month: "short", day: "numeric", timeZone: "UTC" }) })}</>
        )}
      </span>
      {!usage.allowed && !memberBlocked && (
        <Link href={inTeam ? "/settings/team" : "/settings#plan"} className="font-medium text-foreground underline underline-offset-2">
          {inTeam ? t("ai.teamSettings") : usage.plan === "pro" && limit > 0 ? t("ai.upgradeCreator") : t("ai.viewPlans")}
        </Link>
      )}
    </div>
  );
}
