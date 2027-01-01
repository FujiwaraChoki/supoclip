"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { ExternalIcon } from "@/components/icons";

import { RESUME_RETURN_PATH, savePendingGeneration } from "@/lib/pending-generation";
import { HOSTED_APP_URL } from "@/lib/site";
import { cn } from "@/lib/utils";
import { CTA } from "./kit";

/** "youtu.be/x" -> "https://youtu.be/x"; null when it can't be a web address. */
function asLink(value: string): string | null {
  const text = value.trim();
  if (!text) return null;
  try {
    const url = new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`);
    return url.hostname.includes(".") ? url.href : null;
  } catch {
    return null;
  }
}

/**
 * Paste a link, sign up, and find it waiting in the create form: the link travels the same way as
 * one that was sent to checkout. Without a usable link the button is a plain sign-up.
 */
export function LinkField({ authEnabled, className, submitLabel }: { authEnabled: boolean; className?: string; submitLabel?: string }) {
  const t = useTranslations("marketing.combined.hero");
  const [value, setValue] = useState("");

  if (!authEnabled) {
    return (
      <a href={HOSTED_APP_URL} target="_blank" rel="noopener noreferrer" className={cn("inline-flex h-14 items-center gap-2 rounded-full px-7 font-semibold", CTA)}>
        {t("ctaHosted")}<ExternalIcon className="size-4" />
      </a>
    );
  }

  const url = asLink(value);
  const keepLink = () => {
    if (url) savePendingGeneration({ url, fileName: null, durationSeconds: null, live: false, plan: "pro" });
  };

  return (
    <form action="/sign-up" onSubmit={keepLink} className={cn("flex h-15 items-center rounded-full bg-background p-1.5 pl-5 text-foreground shadow-[0_0_0_1px_var(--border),0_12px_40px_-12px_rgb(0_0_0/0.25)] focus-within:ring-2 focus-within:ring-ring", className)}>
      {url && <input type="hidden" name="next" value={RESUME_RETURN_PATH} />}
      <input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        aria-label={t("linkLabel")}
        placeholder={t("linkPlaceholder")}
        className="h-full min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
      />
      <button type="submit" className={cn("h-full shrink-0 rounded-full px-5 font-semibold whitespace-nowrap focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring sm:px-6", CTA)}>
        {submitLabel ?? t("cta")}
      </button>
    </form>
  );
}
