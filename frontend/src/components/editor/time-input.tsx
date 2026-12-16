"use client";

import { useState } from "react";
import { Input } from "@/components/ui/input";

/** Wait until commit so an empty or partially typed number never changes the timing. */
export function TimeInput({ seconds, commit, ...props }: React.ComponentProps<typeof Input> & {
  seconds: number;
  commit: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <Input
      {...props}
      value={draft ?? Number(seconds.toFixed(2))}
      onChange={e => setDraft(e.target.value)}
      onBlur={() => {
        if (draft && Number.isFinite(Number(draft))) commit(Number(draft));
        setDraft(null);
      }}
      onKeyDown={e => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") setDraft(null);
      }}
    />
  );
}
