"use client";

import { useEffect, useRef, useState } from "react";

import { SparklesIcon } from "@/components/icons";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { useOnScreen } from "./use-on-screen";

const LETTER_MS = 45;
const REST_MS = 2200;

/** Types one example after the other into a field. Screen readers get them all as a list. */
export function TypedExamples({ examples }: { examples: string[] }) {
  const reducedMotion = usePrefersReducedMotion();
  const root = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(root);
  const [{ index, letters }, setTyped] = useState({ index: 0, letters: 0 });
  const letter = [...examples[index]];
  const done = letters >= letter.length;

  useEffect(() => {
    if (!onScreen || reducedMotion) return;
    const timer = setTimeout(
      () => setTyped(done ? { index: (index + 1) % examples.length, letters: 0 } : { index, letters: letters + 1 }),
      done ? REST_MS : LETTER_MS,
    );
    return () => clearTimeout(timer);
  }, [onScreen, reducedMotion, done, index, letters, examples.length]);

  return (
    <div ref={root}>
      <p aria-hidden className="flex min-h-14 items-center gap-3 rounded-full border bg-background px-5 py-3 text-left text-base shadow-sm sm:text-lg">
        <SparklesIcon className="size-5 shrink-0 text-muted-foreground" />
        <span className="min-w-0">
          {reducedMotion ? examples[0] : letter.slice(0, letters).join("")}
          <span className="ml-0.5 inline-block h-[1.1em] w-0.5 translate-y-[0.2em] bg-foreground motion-safe:animate-pulse" />
        </span>
      </p>
      <ul className="sr-only">{examples.map((example) => <li key={example}>{example}</li>)}</ul>
    </div>
  );
}
