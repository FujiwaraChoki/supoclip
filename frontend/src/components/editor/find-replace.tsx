"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useStudioSettings } from "@/hooks/use-studio-settings";
import { CORRECTION_LIMIT } from "@/lib/studio-settings";
import { correctWords } from "@/lib/editor/corrections";
import type { EditDocument } from "@/lib/editor/document";

interface Props {
  doc: EditDocument;
  seek: (at: number) => void;
  update: (change: (doc: EditDocument) => EditDocument) => void;
}

export function FindReplace({ doc, seek, update }: Props) {
  const t = useTranslations("editor.library");
  const library = useTranslations("home.studio");
  const { settings, saving, failed, reload, save } = useStudioSettings();
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const find = query.trim().replace(/\s+/g, " ");
  const replace = replacement.trim().replace(/\s+/g, " ");
  const valid = !!find && !!replace && find !== replace;
  const preview = useMemo(() => correctWords(doc, [{ find, replace }]), [doc, find, replace]);
  const remembered = useMemo(() => correctWords(doc, settings?.corrections ?? []), [doc, settings]);
  const entries = settings?.corrections ?? [];
  const current = entries.find(entry => entry.find.normalize().toLowerCase() === find.normalize().toLowerCase());
  const remember = async () => {
    const entry = { find, replace };
    const corrections = current ? entries.map(e => e === current ? entry : e) : [...entries, entry];
    if (await save({ corrections })) toast.success(t("remembered"));
  };
  function apply(result: typeof preview) {
    if (!result.count) return;
    update(d => ({ ...d, words: result.words }));
    if (result.first !== null) seek(result.first);
    toast.success(t("changed", { count: result.count }));
  }
  return (
    <div className="space-y-2 rounded-lg border bg-muted/30 p-3">
      <div className="flex flex-wrap gap-1.5">
        <Input className="min-w-24 flex-1 bg-background" value={query} maxLength={120}
          aria-label={t("find")} placeholder={t("find")} onChange={e => setQuery(e.target.value)} />
        <Input className="min-w-24 flex-1 bg-background" value={replacement} maxLength={120}
          aria-label={t("replacement")} placeholder={t("replacement")} onChange={e => setReplacement(e.target.value)} />
      </div>
      <p className="text-xs text-muted-foreground" aria-live="polite">
        {preview.tooLong ? t("tooLong") : valid ? t("matches", { count: preview.count }) : t("hint")}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" disabled={!valid || !preview.count} onClick={() => apply(preview)}>{t("replaceAll")}</Button>
        <Button type="button" size="sm" variant="outline" onClick={remember}
          disabled={!settings || failed || saving || !valid || (current ? current.replace === replace : entries.length >= CORRECTION_LIMIT)}>
          {current ? library("update") : t("remember")}
        </Button>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">{t("rememberHint")}</p>
      {failed && <Button type="button" size="sm" variant="outline" onClick={() => reload()}>{library("retry")}</Button>}
      {!current && entries.length >= CORRECTION_LIMIT && <p className="text-xs text-muted-foreground">{library("full")}</p>}
      {!!entries.length && (
        <details className="space-y-2 border-t pt-2 text-xs">
          <summary className="cursor-pointer font-medium">{t("corrections", { count: entries.length })}</summary>
          <ul className="max-h-40 overflow-y-auto">
            {entries.map(entry => (
              <li key={entry.find} className="flex min-w-0 items-center justify-between gap-1">
                <button type="button" className="py-1 text-left break-all hover:underline" onClick={() => {
                  setQuery(entry.find);
                  setReplacement(entry.replace);
                }}>{entry.find} → {entry.replace}</button>
                <Button type="button" size="icon-sm" variant="ghost" aria-label={library("remove", { name: entry.find })} disabled={failed || saving}
                  onClick={() => save({ corrections: entries.filter(e => e !== entry) })}><Trash2 className="size-3" /></Button>
              </li>
            ))}
          </ul>
          <Button type="button" size="sm" variant="outline" className="w-full" disabled={!remembered.count}
            onClick={() => apply(remembered)}>{t("apply", { count: remembered.count })}</Button>
        </details>
      )}
    </div>
  );
}
