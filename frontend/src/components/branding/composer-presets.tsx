"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";
import { BookmarkIcon, CheckIcon, ChevronDownIcon, EditIcon, PlusIcon, TrashIcon } from "@/components/icons";
import { toast } from "sonner";

import { DeletePresetDialog } from "@/components/style-learning/delete-preset-dialog";
import { ExampleClip } from "@/components/style-learning/example-clips";
import { PresetDialog, type PresetChanges } from "@/components/style-learning/preset-dialog";
import { lookOf, type CaptionTemplateInfo } from "@/components/style-learning/settings";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useLearning } from "@/hooks/use-learning";
import { ApiRequestError } from "@/lib/api-error";
import { logoUrl } from "@/lib/brand-logo";
import { withFleeceDefault } from "@/lib/fx/edit-style-request";
import { createPreset, deletePreset, lookFromPreset, MAX_PRESET_NAME, presetFromLook, presetKeys, sameLook, updatePreset, type ClipPreset, type PresetLook } from "@/lib/clip-presets";
import { cn } from "@/lib/utils";

const NO_TEMPLATES: readonly CaptionTemplateInfo[] = [];

/** A preset at a glance: its show's logo, else two letters in its own caption colours. */
function PresetIcon({ preset }: { preset: ClipPreset }) {
  const look = lookOf(preset.settings)?.captions;
  if (preset.logo) return (
    <span className="flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-stone-500 p-1">
      {/* eslint-disable-next-line @next/next/no-img-element -- a private image behind the session */}
      <img src={logoUrl(preset.logo.id)} alt="" loading="lazy" className={cn("max-h-full max-w-full object-contain", !preset.logo.enabled && "opacity-40")} />
    </span>
  );
  if (!look) return <span aria-hidden className="flex size-7 shrink-0 items-center justify-center rounded-md bg-stone-500 text-white"><BookmarkIcon className="size-3.5" /></span>;
  const lit = look.highlight === "none" ? undefined : look.highlight_style === "box" ? { background: look.highlight_color, borderRadius: 3 } : { color: look.highlight_color };
  return (
    <span aria-hidden className="flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-stone-800 text-[11px] font-extrabold leading-none" style={{ color: look.color }}>
      <span style={{ textTransform: look.case === "upper" ? "uppercase" : undefined }}>A<span className="px-px" style={lit}>b</span></span>
    </span>
  );
}

/** The create screen's presets: pick a show's saved look, change or delete one, save the current one, or learn them from finished clips. */
export function ComposerPresets({ presets, failed, selected, look, fleece = false, templates = NO_TEMPLATES, disabled = false, open, onOpenChange, onSelect }: {
  /** Undefined while they load. */
  presets: ClipPreset[] | undefined;
  failed: boolean;
  selected: ClipPreset | null;
  /** The form as it stands. */
  look: PresetLook;
  /** This account's clips are made with Fleece, whatever a preset says about edits. */
  fleece?: boolean;
  /** To draw presets that use one of the standard caption styles. */
  templates?: readonly CaptionTemplateInfo[];
  disabled?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Apply this preset, or none. `keepLook`: the form already shows it (it was just saved from the form). */
  onSelect: (preset: ClipPreset | null, keepLook?: boolean) => void;
}) {
  const t = useTranslations("home");
  const tStyles = useTranslations("styles");
  const queryClient = useQueryClient();
  const learning = useLearning();
  const [naming, setNaming] = useState<string | null>(null);
  const [dialog, setDialog] = useState<{ what: "edit" | "delete"; preset: ClipPreset } | null>(null);
  const [busy, setBusy] = useState(false);
  const menu = useRef<HTMLDivElement | null>(null);
  const shownLook = (preset: ClipPreset) => {
    const saved = lookFromPreset(preset);
    return fleece ? { ...saved, editStyle: withFleeceDefault(saved.editStyle) } : saved;
  };
  const edited = selected !== null && !sameLook(look, shownLook(selected));

  const store = (change: (presets: ClipPreset[]) => ClipPreset[]) =>
    queryClient.setQueryData<ClipPreset[]>(presetKeys.all, (current) => change(current ?? []).sort((a, b) => a.name.localeCompare(b.name)));
  const replace = (preset: ClipPreset) => store((current) => [...current.filter((item) => item.id !== preset.id), preset]);
  /** What to tell somebody about a change that didn't work. */
  const explain = (error: unknown) => {
    const code = error instanceof ApiRequestError ? error.code : null;
    if (code === "PRESET_NOT_FOUND") void queryClient.invalidateQueries({ queryKey: presetKeys.all });
    return code === "PRESET_NAME_TAKEN" ? t("presets.nameTaken") : code === "PRESET_NOT_FOUND" ? t("presets.gone") : t("presets.failed");
  };
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    try { await work(); } catch (error) { toast.error(explain(error)); } finally { setBusy(false); }
  };

  const saveNew = () => run(async () => {
    if (!naming?.trim()) return;
    const created = await createPreset({ name: naming, ...presetFromLook(look) });
    replace(created);
    onSelect(created, true);
    toast.success(t("presets.saved", { name: created.name }));
    setNaming(null);
  });
  const update = () => run(async () => {
    if (!selected) return;
    const updated = await updatePreset(selected.id, presetFromLook(look));
    replace(updated);
    onSelect(updated, true);
    toast.success(t("presets.updated", { name: updated.name }));
  });

  /** Back to where the dialog was opened from. */
  const focusRow = (selector: string) => requestAnimationFrame(() => menu.current?.querySelector<HTMLElement>(selector)?.focus());
  const closeDialog = () => {
    if (dialog) focusRow(`[data-preset="${dialog.preset.id}"] [data-action="${dialog.what}"]`);
    setDialog(null);
  };
  const saveEdited = async (preset: ClipPreset, changes: PresetChanges) => {
    try {
      const saved = await updatePreset(preset.id, changes);
      replace(saved);
      // A new name leaves what is in the form alone; new settings or another logo are shown in it.
      if (selected?.id === saved.id) onSelect(saved, changes.settings === undefined && changes.logo === undefined);
      toast.success(t("presets.saved", { name: saved.name }));
      closeDialog();
      return null;
    } catch (error) {
      return explain(error);
    }
  };
  const remove = async (preset: ClipPreset) => {
    try {
      await deletePreset(preset.id);
    } catch (error) {
      const gone = error instanceof ApiRequestError && error.code === "PRESET_NOT_FOUND";
      if (!gone) { toast.error(tStyles("delete.failed")); return false; }
    }
    store((current) => current.filter((item) => item.id !== preset.id));
    if (selected?.id === preset.id) onSelect(null, true);
    toast.success(tStyles("delete.done", { name: preset.name }));
    setDialog(null);
    focusRow("[data-preset] button, [data-learn], [data-save-new]");
    return true;
  };

  return (
    <>
      <Popover open={open} onOpenChange={(next) => { if (!dialog) { onOpenChange(next); if (!next) setNaming(null); } }}>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-tour="composer-presets"
            disabled={disabled}
            aria-label={selected ? `${t("presets.title")}: ${selected.name}` : t("presets.title")}
            title={selected?.name ?? t("presets.title")}
            className="relative"
          >
            <BookmarkIcon className="size-3.5" />
            <span className={cn("max-w-20 truncate sm:max-w-36", !selected && "hidden sm:inline")}>{selected?.name ?? t("presets.chip")}</span>
            {edited && <span className="size-1.5 shrink-0 rounded-full bg-brand" title={t("presets.edited")}><span className="sr-only">{t("presets.edited")}</span></span>}
            <ChevronDownIcon className="size-3 shrink-0 opacity-60" />
            {/* Only for the tour of learning from clips: it opens where this is on the page. */}
            {learning.enabled && <span aria-hidden data-tour="learn-presets" className="pointer-events-none absolute inset-0" />}
          </Button>
        </PopoverTrigger>
        <PopoverContent
          ref={menu}
          align="start"
          collisionPadding={12}
          className="flex max-h-[var(--radix-popover-content-available-height)] w-[min(92vw,336px)] flex-col overflow-y-auto rounded-2xl p-2"
          // A step of a tour that points into this menu keeps it open under its card.
          onInteractOutside={(event) => { if (document.querySelector("[data-feature-tour-settings]")) event.preventDefault(); }}
        >
          <p className="px-2 pt-1 text-sm font-medium">{t("presets.title")}</p>
          <p className="px-2 pb-2 text-xs text-muted-foreground">{t("presets.hint")}</p>
          {failed && <p role="status" className="px-2 pb-2 text-xs text-destructive">{t("presets.loadFailed")}</p>}
          {presets && presets.length > 0 && (
            <div role="group" aria-label={t("presets.title")} className="max-h-72 min-h-24 shrink overflow-y-auto">
              <button type="button" aria-pressed={!selected} onClick={() => { onSelect(null); onOpenChange(false); }} className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm -outline-offset-2 hover:bg-muted">
                <span className="size-7 shrink-0 rounded-md bg-muted" aria-hidden />
                <span className="flex-1 truncate">{t("presets.none")}</span>
                {!selected && <CheckIcon className="size-4" />}
              </button>
              {presets.map((preset) => {
                const picked = selected?.id === preset.id;
                return (
                  <div key={preset.id} data-preset={preset.id} className={cn("flex items-center rounded-lg pr-1 hover:bg-muted", picked && "bg-muted font-semibold")}>
                    <button type="button" aria-pressed={picked} title={preset.name} onClick={() => { onSelect(preset); onOpenChange(false); }} className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm -outline-offset-2">
                      <PresetIcon preset={preset} />
                      <span className="min-w-0 flex-1 truncate">{preset.name}</span>
                      {picked && <CheckIcon className="size-4 shrink-0" />}
                    </button>
                    <Button type="button" variant="ghost" size="icon-sm" data-action="edit" aria-label={tStyles("menu.edit", { name: preset.name })} title={tStyles("menu.editShort")}
                      onClick={() => setDialog({ what: "edit", preset })} className="size-7.5 text-muted-foreground hover:bg-foreground/10 hover:text-foreground"><EditIcon /></Button>
                    <Button type="button" variant="ghost" size="icon-sm" data-action="delete" aria-label={tStyles("menu.delete", { name: preset.name })} title={tStyles("menu.deleteShort")}
                      onClick={() => setDialog({ what: "delete", preset })} className="size-7.5 text-muted-foreground hover:bg-foreground/10 hover:text-destructive"><TrashIcon /></Button>
                  </div>
                );
              })}
            </div>
          )}
          <div className="mt-1 shrink-0 space-y-1">
            {selected && edited && (
              <Button type="button" size="sm" className="w-full" disabled={busy} onClick={() => void update()}><span className="truncate">{t("presets.update", { name: selected.name })}</span></Button>
            )}
            {learning.enabled && (
              <Link href="/learn" data-learn data-tour="learn-from-clips" className="group flex items-center gap-2.5 rounded-lg bg-muted p-2.5 text-left transition-colors hover:bg-accent dark:hover:bg-foreground/15">
                <span aria-hidden className="relative h-[52px] w-11 shrink-0">
                  <ExampleClip index={0} className="absolute left-[9px] top-1 w-[26px] -translate-x-2 -rotate-[7deg] rounded-[5px] ring-[1.5px] ring-popover transition-transform duration-300 ease-out group-hover:-translate-x-[11px] group-hover:-rotate-[11deg] motion-reduce:transition-none" />
                  <ExampleClip index={2} className="absolute left-[9px] top-1 w-[26px] translate-x-2 rotate-[7deg] rounded-[5px] ring-[1.5px] ring-popover transition-transform duration-300 ease-out group-hover:translate-x-[11px] group-hover:rotate-[11deg] motion-reduce:transition-none" />
                </span>
                <span className="min-w-0">
                  <span className="block text-sm font-semibold leading-snug">{tStyles("menu.learn")}</span>
                  <span className="block text-xs leading-snug text-muted-foreground">{tStyles(learning.run ? `menu.run.${learning.run.status}` : "menu.learnHint")}</span>
                </span>
              </Link>
            )}
            {naming !== null ? (
              <form className="flex items-center gap-1.5 p-1" onSubmit={(event) => { event.preventDefault(); event.stopPropagation(); void saveNew(); }}>
                <Input autoFocus value={naming} maxLength={MAX_PRESET_NAME} aria-label={t("presets.name")} placeholder={t("presets.namePlaceholder")} className="h-8"
                  onChange={(event) => setNaming(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setNaming(null); } }} />
                <Button type="submit" size="sm" disabled={busy || !naming.trim()}>{t("presets.save")}</Button>
              </form>
            ) : (
              <button type="button" data-save-new disabled={busy || !presets} onClick={() => setNaming("")} className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted disabled:opacity-50">
                <span aria-hidden className="flex size-7 shrink-0 items-center justify-center rounded-md bg-foreground/[0.06]"><PlusIcon className="size-4" /></span>
                {t("presets.saveNew")}
              </button>
            )}
          </div>
        </PopoverContent>
      </Popover>
      {dialog?.what === "edit" && (
        <PresetDialog key={dialog.preset.id} preset={dialog.preset} templates={templates} canCorrect={learning.enabled} onSave={saveEdited} onDelete={remove} onClose={closeDialog} />
      )}
      {dialog?.what === "delete" && <DeletePresetDialog preset={dialog.preset} templates={templates} onDelete={remove} onClose={closeDialog} />}
    </>
  );
}
