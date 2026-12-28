"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";
import { BookmarkIcon, CheckIcon, ChevronDownIcon, EditIcon, MoreIcon, PlusIcon, TrashIcon } from "@/components/icons";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ApiRequestError } from "@/lib/api-error";
import { logoUrl } from "@/lib/brand-logo";
import { createPreset, deletePreset, lookFromPreset, MAX_PRESET_NAME, presetFromLook, presetKeys, sameLook, updatePreset, type ClipPreset, type PresetLook } from "@/lib/clip-presets";
import { cn } from "@/lib/utils";

/** The create screen's presets: pick a show's saved look, or save the current one. */
export function ComposerPresets({ presets, failed, selected, look, disabled = false, onSelect }: {
  /** Undefined while they load. */
  presets: ClipPreset[] | undefined;
  failed: boolean;
  selected: ClipPreset | null;
  /** The form as it stands. */
  look: PresetLook;
  disabled?: boolean;
  /** Apply this preset, or none. `keepLook`: the form already shows it (it was just saved from the form). */
  onSelect: (preset: ClipPreset | null, keepLook?: boolean) => void;
}) {
  const t = useTranslations("home");
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [naming, setNaming] = useState<{ id: string | null; name: string } | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const edited = selected !== null && !sameLook(look, lookFromPreset(selected));

  const store = (change: (presets: ClipPreset[]) => ClipPreset[]) =>
    queryClient.setQueryData<ClipPreset[]>(presetKeys.all, (current) => change(current ?? []).sort((a, b) => a.name.localeCompare(b.name)));
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } catch (error) {
      const code = error instanceof ApiRequestError ? error.code : null;
      toast.error(code === "PRESET_NAME_TAKEN" ? t("presets.nameTaken") : code === "PRESET_NOT_FOUND" ? t("presets.gone") : t("presets.failed"));
      if (code === "PRESET_NOT_FOUND") void queryClient.invalidateQueries({ queryKey: presetKeys.all });
    } finally {
      setBusy(false);
    }
  };
  const replace = (preset: ClipPreset) => store((current) => [...current.filter((item) => item.id !== preset.id), preset]);

  const submitName = () => run(async () => {
    if (!naming?.name.trim()) return;
    if (naming.id) {
      const renamed = await updatePreset(naming.id, { name: naming.name });
      replace(renamed);
      if (selected?.id === renamed.id) onSelect(renamed, true);
    } else {
      const created = await createPreset({ name: naming.name, ...presetFromLook(look) });
      replace(created);
      onSelect(created, true);
      toast.success(t("presets.saved", { name: created.name }));
    }
    setNaming(null);
  });
  const update = () => run(async () => {
    if (!selected) return;
    const updated = await updatePreset(selected.id, presetFromLook(look));
    replace(updated);
    onSelect(updated, true);
    toast.success(t("presets.updated", { name: updated.name }));
  });
  const remove = (preset: ClipPreset) => run(async () => {
    await deletePreset(preset.id);
    store((current) => current.filter((item) => item.id !== preset.id));
    if (selected?.id === preset.id) onSelect(null, true);
    setDeleting(null);
  });

  const nameForm = (
    <form className="flex items-center gap-1.5 p-1" onSubmit={(event) => { event.preventDefault(); event.stopPropagation(); void submitName(); }}>
      <Input autoFocus value={naming?.name ?? ""} maxLength={MAX_PRESET_NAME} aria-label={t("presets.name")} placeholder={t("presets.namePlaceholder")} className="h-8"
        onChange={(event) => setNaming((current) => current && { ...current, name: event.target.value })}
        onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setNaming(null); } }} />
      <Button type="submit" size="sm" disabled={busy || !naming?.name.trim()}>{t("presets.save")}</Button>
    </form>
  );

  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) { setNaming(null); setDeleting(null); } }}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-tour="composer-presets"
          disabled={disabled}
          aria-label={selected ? `${t("presets.title")}: ${selected.name}` : t("presets.title")}
          title={selected?.name ?? t("presets.title")}
        >
          <BookmarkIcon className="size-3.5" />
          <span className={cn("max-w-20 truncate sm:max-w-36", !selected && "hidden sm:inline")}>{selected?.name ?? t("presets.chip")}</span>
          {edited && <span className="size-1.5 shrink-0 rounded-full bg-brand" title={t("presets.edited")}><span className="sr-only">{t("presets.edited")}</span></span>}
          <ChevronDownIcon className="size-3 shrink-0 opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" collisionPadding={12} className="w-[min(92vw,320px)] rounded-2xl p-2">
        <p className="px-2 pt-1 text-sm font-medium">{t("presets.title")}</p>
        <p className="px-2 pb-2 text-xs text-muted-foreground">{t("presets.hint")}</p>
        {failed && <p role="status" className="px-2 pb-2 text-xs text-destructive">{t("presets.loadFailed")}</p>}
        {presets && presets.length > 0 && (
          <div role="group" aria-label={t("presets.title")} className="max-h-64 overflow-y-auto">
            <button type="button" aria-pressed={!selected} onClick={() => { onSelect(null); setOpen(false); }} className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted">
              <span className="size-7 shrink-0 rounded-md bg-muted" aria-hidden />
              <span className="flex-1 truncate">{t("presets.none")}</span>
              {!selected && <CheckIcon className="size-4" />}
            </button>
            {presets.map((preset) => naming?.id === preset.id ? <div key={preset.id}>{nameForm}</div> : deleting === preset.id ? (
              <div key={preset.id} className="flex items-center gap-1.5 rounded-lg bg-muted px-2 py-1.5">
                <span className="min-w-0 flex-1 truncate text-sm">{t("presets.confirmDelete", { name: preset.name })}</span>
                <Button type="button" variant="ghost" size="sm" className="h-7" onClick={() => setDeleting(null)}>{t("presets.cancel")}</Button>
                <Button type="button" variant="destructive" size="sm" className="h-7" disabled={busy} onClick={() => void remove(preset)}>{t("presets.delete")}</Button>
              </div>
            ) : (
              <div key={preset.id} className={cn("group flex items-center rounded-lg hover:bg-muted", selected?.id === preset.id && "bg-muted font-semibold")}>
                <button type="button" aria-pressed={selected?.id === preset.id} onClick={() => { onSelect(preset); setOpen(false); }} className="flex min-w-0 flex-1 items-center gap-2.5 px-2 py-1.5 text-left text-sm">
                  <span className="flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-stone-500 p-1 text-white">
                    {preset.logo
                      // eslint-disable-next-line @next/next/no-img-element -- a private image behind the session
                      ? <img src={logoUrl(preset.logo.id)} alt="" loading="lazy" className={cn("max-h-full max-w-full object-contain", !preset.logo.enabled && "opacity-40")} />
                      : <BookmarkIcon className="size-3.5" />}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{preset.name}</span>
                  {selected?.id === preset.id && <CheckIcon className="size-4 shrink-0" />}
                </button>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button type="button" variant="ghost" size="icon-sm" aria-label={t("presets.options", { name: preset.name })} className="mr-1 size-7 text-muted-foreground"><MoreIcon /></Button>
                  </DropdownMenuTrigger>
                  {/* Choosing Rename puts the cursor in the name field: don't take it back to this button. */}
                  <DropdownMenuContent align="end" onCloseAutoFocus={(event) => event.preventDefault()}>
                    <DropdownMenuItem onSelect={() => { setDeleting(null); setNaming({ id: preset.id, name: preset.name }); }}><EditIcon />{t("presets.rename")}</DropdownMenuItem>
                    <DropdownMenuItem variant="destructive" onSelect={() => { setNaming(null); setDeleting(preset.id); }}><TrashIcon />{t("presets.delete")}</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            ))}
          </div>
        )}
        <div className="mt-1 space-y-1">
          {selected && edited && (
            <Button type="button" size="sm" className="w-full" disabled={busy} onClick={() => void update()}><span className="truncate">{t("presets.update", { name: selected.name })}</span></Button>
          )}
          {naming && naming.id === null ? nameForm : (
            <Button type="button" variant="ghost" size="sm" className="w-full justify-start" disabled={busy || !presets} onClick={() => { setDeleting(null); setNaming({ id: null, name: "" }); }}>
              <PlusIcon />{t("presets.saveNew")}
            </Button>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
