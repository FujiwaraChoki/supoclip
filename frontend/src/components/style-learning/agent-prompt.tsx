"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";

import { SECTION_TITLE } from "@/components/app/page";
import { CheckIcon, CopyIcon, EyeIcon, LoadingIcon } from "@/components/icons";
import { learnKey, rememberedKey } from "@/components/style-learning/learn-key";
import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/copy-text";
import { cn } from "@/lib/utils";

/** Something to blur while the key is hidden. The key itself isn't on the page then. */
const COVER = "slk_x7Kq2xVb9TmZ4hRw8";

/**
 * Copies text that still has to be fetched. Safari only lets a page write to the clipboard during the click, so it is
 * given the promise; whoever can't take one gets the text when it is there.
 */
async function copyLater(text: Promise<string>, manualLabel: string) {
  if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": text.then((value) => new Blob([value], { type: "text/plain" })) })]);
      return "copied" as const;
    } catch { /* below */ }
  }
  return copyText(await text, { manualLabel });
}

/** What to paste into the person's own agent. The key in it is made when it is first needed, and stays covered until asked for. */
export function AgentPrompt({ runId, onHandedOver }: { runId: string; /** The prompt was copied: an agent is probably on its way. */ onHandedOver: () => void }) {
  const t = useTranslations("styles");
  const tCommon = useTranslations("common");
  const [shown, setShown] = useState<string | null>(null);
  const [busy, setBusy] = useState<"copy" | "show" | null>(null);
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const lines = (site: string) => [t("agent.prompt.help"), t("agent.prompt.guide", { url: `${site}/learn.md` }), t("agent.prompt.clips"), t("agent.prompt.pick"), t("agent.prompt.changes"), t("agent.prompt.only"), t("agent.prompt.finish")];
  // The address people see is the one they are on, so it is right on their own server too.
  const [site, setSite] = useState("");
  useEffect(() => setSite(window.location.origin), []);

  const copy = async () => {
    setBusy("copy");
    const origin = window.location.origin;
    try {
      const outcome = await copyLater(
        learnKey(runId).then((key) => [...lines(origin), `${t("agent.prompt.key")} ${key}`].join("\n\n")), tCommon("copy.manual"),
      );
      // A key that is showing may have been replaced by a newer one.
      if (shown) setShown(rememberedKey(runId) ?? shown);
      if (outcome === "copied") {
        setCopied(true);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 2000);
      }
      onHandedOver();
    } catch {
      toast.error(t("agent.keyFailed"));
    } finally {
      setBusy(null);
    }
  };
  const toggle = async () => {
    if (shown) { setShown(null); return; }
    setBusy("show");
    try { setShown(await learnKey(runId)); } catch { toast.error(t("agent.keyFailed")); } finally { setBusy(null); }
  };

  return (
    <section aria-labelledby="learn-agent" className="flex min-w-0 flex-col rounded-xl bg-card p-5 shadow-surface">
      <h2 id="learn-agent" className={SECTION_TITLE}>{t("agent.title")}</h2>
      <p className="mt-0.5 text-sm text-muted-foreground">{t("agent.body")}</p>
      <div className="my-4 flex-1 space-y-2 rounded-lg bg-muted px-4 py-3.5 text-[13.5px] leading-relaxed">
        {lines(site).map((line) => <p key={line} className="[overflow-wrap:anywhere]">{line}</p>)}
        <p>
          {t("agent.prompt.key")}{" "}
          <span className="rounded bg-foreground/[0.07] px-1.5 py-0.5 font-mono text-xs [overflow-wrap:anywhere]">
            {shown ?? (
              <>
                <span aria-hidden className="select-none blur-[5px]">{COVER}</span>
                <span className="sr-only select-none">{t("agent.keyHidden")}</span>
              </>
            )}
          </span>
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" onClick={() => void copy()} disabled={busy !== null} aria-live="polite">
          {busy === "copy" ? <LoadingIcon className="animate-spin" /> : copied ? <CheckIcon /> : <CopyIcon />}{copied ? t("agent.copied") : t("agent.copy")}
        </Button>
        <Button type="button" variant="secondary" aria-pressed={shown !== null} onClick={() => void toggle()} disabled={busy !== null}>
          {busy === "show" ? <LoadingIcon className="animate-spin" /> : <EyeIcon className={cn(shown && "opacity-60")} />}{shown ? t("agent.hide") : t("agent.show")}
        </Button>
      </div>
      <p className="mt-2.5 text-pretty text-[12.5px] leading-snug text-muted-foreground">{t("agent.note")}</p>
    </section>
  );
}
