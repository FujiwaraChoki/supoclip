"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { ChevronDown, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useCopyText } from "@/lib/copy-text";
import { cn } from "@/lib/utils";

/** A clip's transcript. Phones start with it closed, so the video and its buttons keep the screen. */
export function ClipTranscript({ text }: { text: string }) {
  const t = useTranslations("task");
  const copyText = useCopyText();
  const [open, setOpen] = useState(false);
  const paragraph = useRef<HTMLParagraphElement>(null);
  return (
    <section className="border-t pt-3">
      <div className="flex min-h-9 items-center gap-1">
        <h3 className="text-sm font-semibold max-md:flex-1">
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
            className="flex w-full items-center gap-2 rounded-md py-2 text-left focus-visible:outline-2 focus-visible:outline-ring md:hidden">
            {t("transcript.heading")}<ChevronDown className={cn("size-4 text-muted-foreground", open && "rotate-180")} />
          </button>
          <span className="max-md:hidden">{t("transcript.heading")}</span>
        </h3>
        <Button variant="ghost" size="icon" className={cn("text-muted-foreground", !open && "max-md:hidden")}
          aria-label={t("copyTranscript")} title={t("copyTranscript")}
          onClick={() => void copyText(text, paragraph.current)}><Copy /></Button>
      </div>
      <p ref={paragraph} className={cn("mt-1 max-h-64 overflow-y-auto text-[15px] leading-7 break-words whitespace-pre-wrap text-foreground/80", !open && "max-md:hidden")}>{text}</p>
    </section>
  );
}
