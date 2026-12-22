"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { ChevronDown, LockKeyhole } from "lucide-react";
import { toast } from "sonner";
import { CaptionPosition, CaptionSample, type SampleTemplate } from "@/components/caption-sample";
import { CaptionStyleTiles } from "@/components/caption-style-tiles";
import { CaptionSizeControl } from "@/components/caption-size-control";
import { FontSelectOption, type FontOption } from "@/components/font-select-option";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription, SheetFooter } from "@/components/ui/sheet";
import { useStudioSettings } from "@/hooks/use-studio-settings";
import { formatSupportMessage, parseApiError } from "@/lib/api-error";
import { draftCacheKey, readDraft } from "@/lib/editor/draft-cache";
import { buildFontOptionsPayload, FONT_TEMPLATE_DEFAULT_VALUE } from "@/lib/font-options";
import type { WallClip } from "./clip-wall";
import { isFxTemplate } from "@/lib/fx/core/types";

interface Props {
  fxEnabled?: boolean;
  task: {
    id: string;
    font_family?: string | null;
    font_size?: number | null;
    font_color?: string | null;
    caption_template?: string;
    caption_position?: number;
  };
  clips: WallClip[];
  close: () => void;
  refresh: () => void;
}

function protectedClip(task: string, clip: WallClip) {
  if (clip.editor_status && !["restyled", "restyle_failed"].includes(clip.editor_status)) return true;
  const draft = readDraft(draftCacheKey(`/api/tasks/${task}/clips/${clip.id}/editor`));
  return !!draft?.unsaved && draft.basis === clip.filename;
}

export function RestyleSheet({ task, clips, close, refresh, fxEnabled = false }: Props) {
  const t = useTranslations("task");
  const { settings, failed, reload } = useStudioSettings();
  const [fonts, setFonts] = useState<FontOption[]>([]);
  const [templates, setTemplates] = useState<SampleTemplate[]>([]);
  const [family, setFamily] = useState(task.font_family ?? null);
  const [size, setSize] = useState(task.font_size ?? null);
  const [color, setColor] = useState(task.font_color ?? null);
  const [template, setTemplate] = useState(task.caption_template || "default");
  const [position, setPosition] = useState<number | null>(task.caption_position ?? null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selection, setSelection] = useState<string[]>(() =>
    clips.filter(c => !protectedClip(task.id, c)).map(c => c.id));
  const eligible = clips.filter(c => !protectedClip(task.id, c));
  const selected = eligible.filter(c => selection.includes(c.id));
  const allowFx = fxEnabled || isFxTemplate(task.caption_template);
  const styles = settings?.styles.filter(item => allowFx || !isFxTemplate(item.captions.template)) ?? [];
  const style = styles.find(s => s.name === saved);
  const [templatesPending, setTemplatesPending] = useState(true);
  const activeTemplate = templates.find(s => s.id === (style?.captions.template ?? template));
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    void fetch("/api/fonts", options).then(r => r.ok && r.json()).then(data => setFonts(data?.fonts ?? [])).catch(() => {});
    void fetch("/api/caption-templates?include=" + (allowFx ? "fx,studio" : "studio"), options).then(r => r.ok && r.json()).then(data => setTemplates(data?.templates ?? [])).catch(() => {})
      .finally(() => { if (!controller.signal.aborted) setTemplatesPending(false); });
    return () => controller.abort();
  }, [allowFx]);

  async function apply() {
    const ids = selected.filter(c => !protectedClip(task.id, c)).map(c => c.id);
    if (busy || !ids.length) return;
    setBusy(true);
    try {
      const response = await fetch(`/api/tasks/${task.id}/restyle`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          clip_ids: ids,
          ...(style ? { captions: style.captions, placement: style.placement } : {
            ...buildFontOptionsPayload(family, size, color), caption_template: template, caption_position: position,
          }),
        }),
      });
      if (!response.ok) throw new Error(formatSupportMessage(await parseApiError(response, t("errors.applySettings"))));
      const data = await response.json();
      if (data.queued?.length) toast.success(t("batch.queued", { count: data.queued.length }));
      if (data.skipped?.length) toast.error(t("batch.skipped", { count: data.skipped.length }));
      refresh();
      close();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t("errors.applySettings"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open onOpenChange={open => { if (!open && !busy) close(); }}>
      <SheetContent side="right" className="w-full gap-0 sm:max-w-md">
        <SheetHeader className="shrink-0 pr-10">
          <SheetTitle>{t("settingsTitle")}</SheetTitle>
          <SheetDescription>{t("settingsBody")}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 pb-4">
          <div className="sticky top-0 z-10 space-y-2 bg-background py-1">
            {!style && templatesPending && !activeTemplate ? <div role="status" className="aspect-[1080/436] animate-pulse rounded-xl bg-muted" /> : <CaptionSample template={activeTemplate} saved={style} text={selected[0]?.text ?? eligible[0]?.text ?? ""}
              font={family} size={size} color={color} position={position} />}
          </div>
          {failed && <Button size="sm" variant="outline" onClick={() => reload()}>{t("batch.retry")}</Button>}
          {!!styles.length && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant={style ? "outline" : "default"} onClick={() => setSaved(null)}>{t("batch.custom")}</Button>
              {styles.map(item => (
                <Button size="sm" key={item.name} className="max-w-full" variant={saved === item.name ? "default" : "outline"}
                  onClick={() => setSaved(item.name)}><span className="truncate">{item.name}</span></Button>
              ))}
            </div>
          )}
          {!style && <>
            <fieldset className="min-w-0 space-y-3">
              <legend className="sr-only">{t("captionTemplate")}</legend>
              <CaptionStyleTiles
                options={templates.length ? templates : [{ id: template, name: template === "default" ? t("defaultTemplate") : template }]}
                value={template} onChange={setTemplate} disabled={busy} className="sm:grid-cols-3"
              />
            </fieldset>
            <details className="group rounded-xl border">
              <summary className="flex cursor-pointer list-none items-center justify-between px-3 py-2.5 text-sm font-medium [&::-webkit-details-marker]:hidden">
                {t("batch.more")}<ChevronDown className="size-4 text-muted-foreground group-open:rotate-180" />
              </summary>
              <div className="space-y-4 border-t p-3">
                <div className="min-w-0 space-y-1">
                  <label className="text-sm text-muted-foreground">{t("font")}</label>
                  <Select value={family ?? FONT_TEMPLATE_DEFAULT_VALUE} onValueChange={v => setFamily(v === FONT_TEMPLATE_DEFAULT_VALUE ? null : v)}>
                    <SelectTrigger aria-label={t("font")} className="w-full"><SelectValue placeholder={t("templateDefault")} /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value={FONT_TEMPLATE_DEFAULT_VALUE}>{t("templateDefault")}</SelectItem>
                      {fonts.map(font => <FontSelectOption key={font.name} font={font} />)}
                    </SelectContent>
                  </Select>
                </div>
                <CaptionSizeControl value={size} onChange={setSize} disabled={busy} />
                <CaptionPosition value={position} onChange={setPosition} disabled={busy} />
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-2 text-sm text-muted-foreground">
                    {t("color")}
                    <input type="color" className="h-8 w-10 cursor-pointer" value={color ?? activeTemplate?.font_color ?? "#ffffff"}
                      onChange={e => setColor(e.target.value)} />
                  </label>
                  <Button size="sm" variant="outline" aria-pressed={!color} onClick={() => setColor(null)}>{t("templateDefault")}</Button>
                </div>
              </div>
            </details>
          </>}
          <fieldset disabled={busy} className="min-w-0 space-y-2">
            <legend className="mb-2 text-sm font-medium">{t("batch.selection")}</legend>
            {eligible.length > 3 && (
              <div className="flex flex-wrap items-center gap-1">
                <Button size="sm" variant="outline" onClick={() => setSelection(eligible.map(c => c.id))}>{t("batch.all")}</Button>
                <Button size="sm" variant="ghost" onClick={() => setSelection([])}>{t("batch.clear")}</Button>
              </div>
            )}
            <div className="max-h-40 divide-y overflow-y-auto rounded-xl border">
              {clips.map(c => {
                const locked = !eligible.includes(c);
                const title = c.hook_title?.trim() || c.text?.trim() || t("clipNumber", { order: c.clip_order });
                return <label key={c.id} className="flex items-center gap-2 px-3 py-2 text-sm has-disabled:text-muted-foreground">
                  <input type="checkbox" checked={!locked && selection.includes(c.id)} disabled={locked}
                    aria-label={t("clipNumber", { order: c.clip_order })} className="size-4 shrink-0 accent-primary"
                    onChange={e => setSelection(e.target.checked ? [...selection, c.id] : selection.filter(id => id !== c.id))} />
                  <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{c.start_time}</span>
                  <span className="min-w-0 flex-1 truncate">{title}</span>
                  {locked && <LockKeyhole className="size-3.5" aria-label={t("batch.locked")} />}
                </label>;
              })}
            </div>
            {eligible.length < clips.length && <p className="text-xs leading-relaxed text-muted-foreground">{t("batch.protected")}</p>}
          </fieldset>
        </div>
        <SheetFooter className="shrink-0 border-t">
          {!!selected.length && <p className="text-xs text-muted-foreground">{t("batch.effect")}</p>}
          <Button onClick={apply} disabled={busy || !selected.length}>
            {busy ? t("applying") : t("batch.apply", { count: selected.length })}
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
