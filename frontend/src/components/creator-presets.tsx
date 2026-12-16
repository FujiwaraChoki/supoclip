"use client";

import { useState } from "react";
import { Star, Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useStudioSettings } from "@/hooks/use-studio-settings";
import { LIBRARY_LIMIT, type CreatorPreset, type StudioSettings } from "@/lib/studio-settings";
import { cn } from "@/lib/utils";

interface Props {
  initial?: StudioSettings;
  changed: (settings: StudioSettings) => void;
  current: Omit<CreatorPreset, "name">;
  active?: string;
  apply: (preset: CreatorPreset) => void;
  disabled: boolean;
}

export function CreatorPresets({ initial, changed, current, active, apply, disabled }: Props) {
  const t = useTranslations("home");
  const library = useTranslations("home.studio");
  const { settings, failed, reload, saving, save } = useStudioSettings(initial, changed);
  const [name, setName] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const presets = settings?.presets ?? [];
  const label = name.trim();
  const previous = presets.find(preset => preset.name.normalize().toLowerCase() === label.normalize().toLowerCase());
  const locked = saving || failed || !settings || disabled;

  async function store() {
    if (locked || !label || (!previous && presets.length >= LIBRARY_LIMIT)) return;
    const entry = { ...current, name: previous?.name ?? label };
    const saved = await save({ presets: previous
      ? presets.map(p => p === previous ? entry : p) : [...presets, entry] });
    if (saved) {
      toast.success(t("presets.saved", { name: entry.name }));
      setName("");
    }
  }

  return <div className="space-y-4">
    <div className="space-y-1">
      <h3 className="text-sm font-medium">{t("presets.title")}</h3>
      <p className="text-xs leading-relaxed text-muted-foreground">{t("presets.hint")}</p>
    </div>
    <div className="flex flex-wrap gap-2">
      <Input className="min-w-24 flex-1" aria-label={t("presets.name")} maxLength={48} placeholder={t("presets.name")}
        value={name} onChange={event => setName(event.target.value)}
        onKeyDown={event => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing) { event.preventDefault(); void store(); }
        }} />
      <Button type="button" onClick={store} disabled={locked || !label || (!previous && presets.length >= LIBRARY_LIMIT)}>
        {previous ? library("update") : t("presets.save")}
      </Button>
    </div>
    {failed && <Button type="button" variant="outline" size="sm" onClick={() => reload()}>{library("retry")}</Button>}
    {presets.length >= LIBRARY_LIMIT && <p className="text-xs text-muted-foreground">{library("full")}</p>}
    {!!presets.length && <>
      <p className="text-xs leading-relaxed text-muted-foreground">{t("presets.defaultHint")}</p>
      <ul className="divide-y">
        {presets.map(preset => {
          const pinned = settings?.defaultPreset === preset.name;
          const action = t(pinned ? "presets.unpin" : "presets.pin", { name: preset.name });
          const workflow = preset.settings.workflow;
          const length = workflow && (workflow === "series" || workflow === "recap" || workflow === "trailer")
            ? t(`lengthByWorkflow.${workflow}.${preset.settings.lengths?.[workflow] ?? "auto"}`)
            : t(`clipLength.${preset.clipLength}`);
          return <li key={preset.name} className="flex min-w-0 items-center gap-1 py-2">
            <button type="button" onClick={() => apply(preset)} disabled={locked}
              aria-label={t("presets.use", { name: preset.name })} aria-pressed={preset.name === active}
              className="min-w-0 flex-1 rounded-lg p-2 text-left hover:bg-muted aria-pressed:bg-accent disabled:opacity-50">
              <span className="block truncate text-sm font-medium">{preset.name}</span>
              <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                {length} · {t(`framingOptions.${preset.settings.outputFormat ?? "vertical"}.label`)}
              </span>
            </button>
            {removing === preset.name ? (
              <div className="flex flex-wrap gap-1">
                <Button type="button" size="sm" variant="destructive" disabled={locked}
                  onClick={async () => {
                    if (await save({ presets: presets.filter(p => p !== preset) })) setRemoving(null);
                  }}>{t("presets.delete")}</Button>
                <Button type="button" size="sm" variant="outline" onClick={() => setRemoving(null)}>{t("presets.cancel")}</Button>
              </div>
            ) : <>
              <Button type="button" variant="ghost" size="icon-sm" aria-pressed={pinned} aria-label={action} title={action} disabled={locked}
                onClick={async () => {
                  if (await save({ defaultPreset: pinned ? null : preset.name })) {
                    if (!pinned) apply(preset);
                    toast.success(t(pinned ? "presets.unpinned" : "presets.pinned", { name: preset.name }));
                  }
                }}>
                <Star className={cn("size-4", pinned && "fill-amber-400 text-amber-500")} />
              </Button>
              <Button type="button" variant="ghost" size="icon-sm" aria-label={library("remove", { name: preset.name })}
                disabled={locked} onClick={() => setRemoving(preset.name)}><Trash2 className="size-4" /></Button>
            </>}
          </li>;
        })}
      </ul>
    </>}
  </div>;
}
