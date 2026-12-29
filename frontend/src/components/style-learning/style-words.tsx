"use client";

import { Fragment, useEffect, useRef, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";

import { describe, ROWS, type Phrase, type Row, type Settings } from "@/components/style-learning/settings";
import { cn } from "@/lib/utils";

/** Briefly marks what a correction changed. A new `mark` marks it again. */
export function Marked({ mark, className, children }: { /** 0 = nothing to mark. */ mark: number; className?: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!mark) return;
    const on = { backgroundColor: "var(--accent)", boxShadow: "0 0 0 6px var(--accent)" };
    box.current?.animate?.([on, { ...on, offset: 0.5 }, { backgroundColor: "transparent", boxShadow: "0 0 0 6px transparent" }], { duration: 2000, easing: "ease-out" });
  }, [mark]);
  return <div ref={box} data-marked={mark || undefined} className={cn("rounded-md", className)}>{children}</div>;
}

function Words({ phrases }: { phrases: Phrase[] }) {
  const t = useTranslations("styles");
  const comma = useLocale() === "zh" ? "，" : ", ";
  return phrases.map(({ message, values, color }, index) => (
    <Fragment key={message}>
      {index > 0 && comma}
      {t.rich(`describe.${message}`, {
        ...values,
        ...(values?.color ? { color: t(`colors.${values.color}`) } : {}),
        c: (name) => (
          <span className="whitespace-nowrap">
            <span aria-hidden className="mr-1 inline-block size-3 rounded-[3px] align-[-1.5px] shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--foreground)_18%,transparent)]" style={{ background: color }} />
            {name}
          </span>
        ),
      })}
    </Fragment>
  ));
}

/** What a preset does, in words. */
export function StyleWords({ settings, changed, mark = 0 }: { settings: Settings; /** The rows a correction just changed. */ changed?: readonly Row[]; mark?: number }) {
  const t = useTranslations("styles");
  const rows = describe(settings);
  return (
    <dl className="grid grid-cols-[minmax(4.5rem,auto)_1fr] gap-x-4 gap-y-1.5 text-sm sm:grid-cols-[92px_1fr]">
      {ROWS.map((row) => (
        <Fragment key={row}>
          <dt className="text-muted-foreground">{t(`rows.${row}`)}</dt>
          <dd className="min-w-0 text-pretty"><Marked mark={changed?.includes(row) ? mark : 0}><Words phrases={rows[row]} /></Marked></dd>
        </Fragment>
      ))}
    </dl>
  );
}
