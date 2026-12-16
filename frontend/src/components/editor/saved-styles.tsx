"use client";

import { useEffect, useState } from "react";
import { Bookmark, Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useStudioSettings } from "@/hooks/use-studio-settings";
import { textTransform, type EditDocument } from "@/lib/editor/document";
import { LIBRARY_LIMIT, parseCaptionStyle, type SavedStyle } from "@/lib/studio-settings";

export function SavedStyles({ doc, update }: {
  doc: EditDocument;
  update: (change: (doc: EditDocument) => EditDocument) => void;
}) {
  const t = useTranslations("editor");
  const library = useTranslations("home.studio");
  const [name, setName] = useState("");
  const { settings, saving, failed, reload, save } = useStudioSettings();
  const [legacy, setLegacy] = useState<EditDocument["captions"] | null>(null);
  useEffect(() => {
    try {
      setLegacy(parseCaptionStyle(JSON.parse(localStorage.getItem("supoclip-caption-style") ?? "null")));
    } catch {
      // Older device-local styles are optional. Import only at the owner's request.
    }
  }, []);
  const styles = settings?.styles ?? [];
  const label = name.trim();
  const existing = styles.find(e => e.name.normalize().toLowerCase() === label.normalize().toLowerCase());
  function apply({ captions, placement }: Omit<SavedStyle, "name">) {
    update(d => ({ ...d, captions, textTransforms: { ...d.textTransforms, captions: placement } }));
  }
  async function store() {
    const entry = { name: label, captions: doc.captions, placement: textTransform(doc, "captions") };
    if (await save({ styles: existing ? styles.map(s => s === existing ? entry : s) : [...styles, entry] })) {
      setName("");
      toast.success(t("captions.saved"));
    }
  }
  return (
    <details className="space-y-2 rounded-xl border px-3 py-2">
      <summary className="cursor-pointer text-sm font-medium">{t("library.styles", { count: styles.length })}</summary>
      <p className="text-xs text-muted-foreground">{t("library.styleHint")}</p>
      <div className="flex flex-wrap gap-1.5">
        <Input aria-label={t("library.name")} placeholder={t("library.name")} maxLength={48}
          value={name} onChange={e => setName(e.target.value)} className="h-8 min-w-24 flex-1" />
        <Button type="button" size="sm" variant="outline" disabled={!label || failed || !settings || saving || (!existing && styles.length >= LIBRARY_LIMIT)}
          onClick={store}><Bookmark className="size-3.5" />{existing ? library("update") : t("captions.saveStyle")}</Button>
      </div>
      {failed && <Button type="button" variant="outline" size="sm" onClick={() => reload()}>{library("retry")}</Button>}
      {styles.length >= LIBRARY_LIMIT && <p className="text-xs text-muted-foreground">{library("full")}</p>}
      <ul className="max-h-48 space-y-1 overflow-y-auto">
        {styles.map(entry => (
          <li key={entry.name} className="flex min-w-0 items-center gap-1">
            <Button type="button" variant="ghost" size="sm" className="min-w-0 flex-1 justify-start"
              onClick={() => apply(entry)}>
              <span className="rounded bg-stone-800 px-1.5" style={{ color: entry.captions.accent }}>Aa</span>
              <span className="truncate">{entry.name}</span>
            </Button>
            <Button type="button" size="icon-sm" variant="ghost" disabled={failed || saving}
              aria-label={library("remove", { name: entry.name })}
              onClick={() => save({ styles: styles.filter(s => s !== entry) })}><Trash2 className="size-3.5" /></Button>
          </li>
        ))}
      </ul>
      {legacy && (
        <Button variant="outline" size="sm" onClick={() => apply({ captions: legacy, placement: { x: 0, y: 0, scale: 1 } })}>
          {t("library.device")}
        </Button>
      )}
    </details>
  );
}
