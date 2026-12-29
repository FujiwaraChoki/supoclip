"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { PebbleIcon } from "@/components/agent/agent-mark";
import { ArrowUpIcon, CheckIcon, InfoIcon, LoadingIcon } from "@/components/icons";
import { sameSettings, type Settings } from "@/components/style-learning/settings";
import { Button } from "@/components/ui/button";
import { ApiRequestError } from "@/lib/api-error";
import { correctSettings } from "@/lib/style-learning";

const MAX_INSTRUCTION_CHARS = 500;
type Note = { text: string; ok: boolean };

/**
 * Say what is wrong with a preset and Claude changes its settings. The caller holds the settings, and may refuse them
 * (`onCorrect` answers false when they couldn't be stored).
 */
export function CorrectWithAi({ settings, label, placeholder, ideas = [], startOpen = false, canUndo, onCorrect, onUndo, onBusy }: {
  settings: Settings;
  label: string;
  placeholder: string;
  ideas?: readonly string[];
  /** Show the field at once instead of a button for it. */
  startOpen?: boolean;
  canUndo: boolean;
  onCorrect: (settings: Settings) => boolean | void | Promise<boolean | void>;
  onUndo: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const t = useTranslations("styles");
  const locale = useLocale();
  const [open, setOpen] = useState(startOpen);
  const [text, setText] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const field = useRef<HTMLInputElement | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const busy = asked !== null;

  const send = async (instruction: string) => {
    const wish = instruction.trim();
    if (!wish || busy) return;
    setAsked(wish);
    setNote(null);
    onBusy(true);
    try {
      const answer = await correctSettings({ settings, instruction: wish, locale });
      if (!alive.current) return;
      const changed = !sameSettings(settings, answer.settings);
      const stored = !changed || (await onCorrect(answer.settings)) !== false;
      if (!alive.current) return;
      if (stored) { setText(""); setNote({ text: answer.reply, ok: changed }); }
    } catch (error) {
      if (!alive.current) return;
      const code = error instanceof ApiRequestError ? error.code : null;
      // What they wrote stays in the field, so trying again is one press.
      setText(wish);
      setNote({ ok: false, text: t(code === "DAILY_LIMIT" ? "correct.limit" : code === "LEARNER_UNAVAILABLE" ? "correct.unavailable" : code === "NOT_POSSIBLE" ? "correct.notPossible" : "correct.failed") });
    } finally {
      if (alive.current) { setAsked(null); onBusy(false); requestAnimationFrame(() => field.current?.focus()); }
    }
  };

  return (
    <div>
      <div role="status" className="text-sm">
        {busy ? (
          <p className="mb-2 flex items-center gap-2"><LoadingIcon className="size-4 shrink-0 animate-spin" /><span className="min-w-0 break-words">{t("correct.busy", { wish: asked })}</span></p>
        ) : note && (
          <div className="mb-2 flex items-start gap-2">
            {note.ok ? <CheckIcon className="mt-0.5 size-4 shrink-0" /> : <InfoIcon className="mt-0.5 size-4 shrink-0" />}
            <span className="min-w-0 break-words">{note.text}</span>
            {note.ok && canUndo && (
              <Button type="button" variant="ghost" size="sm" className="-my-1 h-7 px-2 font-semibold" onClick={() => { onUndo(); setNote(null); field.current?.focus(); }}>{t("correct.undo")}</Button>
            )}
          </div>
        )}
      </div>
      {!open ? (
        <Button type="button" variant="secondary" onClick={() => { setOpen(true); requestAnimationFrame(() => field.current?.focus()); }}><PebbleIcon className="size-4" />{t("correct.open")}</Button>
      ) : (
        <>
          {/* The create form is around it in React, though not on the page. */}
          <form onSubmit={(event) => { event.preventDefault(); event.stopPropagation(); void send(text); }}
            className="flex items-center gap-2 rounded-[10px] bg-muted py-1.5 pl-3 pr-1.5 ring-inset transition-shadow focus-within:ring-[1.5px] focus-within:ring-foreground">
            <PebbleIcon className="size-5" />
            <input ref={field} value={text} readOnly={busy} maxLength={MAX_INSTRUCTION_CHARS} aria-label={label} placeholder={placeholder} autoComplete="off"
              onChange={(event) => setText(event.target.value)}
              className="h-8 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground read-only:opacity-60 md:text-sm" />
            <Button type="submit" size="icon-sm" disabled={busy || !text.trim()} aria-label={t("correct.send")}><ArrowUpIcon /></Button>
          </form>
          {ideas.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {ideas.map((idea) => (
                <button key={idea} type="button" disabled={busy} onClick={() => void send(idea)}
                  className="min-h-7 rounded-md bg-muted px-2.5 py-0.5 text-left text-[13px] font-medium text-muted-foreground transition-colors hover:bg-foreground/10 hover:text-foreground disabled:opacity-50">{idea}</button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
