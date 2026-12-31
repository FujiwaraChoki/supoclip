"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ExternalIcon } from "@/components/icons";
import { checkableLink } from "@/lib/source-check";
import { HOSTED_APP_URL } from "@/lib/site";
import { cn } from "@/lib/utils";
import { CTA } from "./kit";

/** "youtu.be/x" -> "https://youtu.be/x"; null unless it is a video or stream SupoClip can take. */
export function videoLink(value: string): string | null {
  const text = value.trim();
  if (!text) return null;
  const url = /^https?:\/\//i.test(text) ? text : `https://${text}`;
  return checkableLink(url, { live: true }) ? url : null;
}

/** Paste a link and start. The page answers with its sign-up dialog, so nobody leaves to make an account. */
export function LinkForm({ authEnabled, onStart, className }: {
  authEnabled: boolean;
  onStart: (url: string | null) => void;
  className?: string;
}) {
  const t = useTranslations("marketing.footage.hero");
  const [value, setValue] = useState("");

  if (!authEnabled) {
    return (
      <a href={HOSTED_APP_URL} target="_blank" rel="noopener noreferrer" className={cn("inline-flex h-14 items-center gap-2 rounded-full px-7 font-semibold", CTA)}>
        {t("ctaHosted")}<ExternalIcon className="size-4" />
      </a>
    );
  }

  return (
    // `action` keeps the button working before the page has hydrated.
    <form
      action="/sign-up"
      data-link-form
      onSubmit={(event) => { event.preventDefault(); onStart(videoLink(value)); }}
      className={cn("flex h-15 items-center rounded-full bg-background p-1.5 pl-5 max-sm:pl-4.5 text-foreground shadow-[0_0_0_1px_var(--input),0_14px_36px_-16px_rgb(0_0_0/0.3)] focus-within:ring-2 focus-within:ring-ring", className)}
    >
      <input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        aria-label={t("linkLabel")}
        placeholder={t("linkPlaceholder")}
        className="h-full min-w-0 flex-1 bg-transparent text-base outline-none text-ellipsis placeholder:text-muted-foreground max-sm:placeholder:text-sm max-[24rem]:placeholder:text-[0.8125rem]"
      />
      <button type="submit" className={cn("h-full shrink-0 rounded-full px-4 font-semibold whitespace-nowrap max-[24rem]:px-3.5 max-[24rem]:text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring sm:px-6", CTA)}>
        {t("cta")}
      </button>
    </form>
  );
}
