"use client";

import { useId, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { LogoControls } from "@/components/branding/logo-controls";
import { CloseIcon, TrashIcon } from "@/components/icons";
import { CorrectWithAi } from "@/components/style-learning/correct-with-ai";
import { DeletePresetDialog } from "@/components/style-learning/delete-preset-dialog";
import { BrandedPreview, sameLogo } from "@/components/style-learning/logo-dialog";
import {
  captionSize, changeLook, choose, colorName, lookOf, pausesOf, placeOf, previewLook, sameSettings, titleSize,
  type CaptionTemplateInfo, type Settings,
} from "@/components/style-learning/settings";
import { Marked } from "@/components/style-learning/style-words";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { parseLogo } from "@/lib/brand-logo";
import { CLIP_LENGTHS } from "@/lib/clip-duration";
import { lookFromPreset, MAX_PRESET_NAME, type ClipPreset } from "@/lib/clip-presets";
import type { Pace } from "@/lib/own-look";
import { cn } from "@/lib/utils";

const PALETTE = ["#22E36A", "#1FD6C4", "#3D8BFF", "#A259FF", "#FF5FA8", "#FF3B30", "#FF8A1F", "#FFE11A", "#FFFFFF"];

export type PresetChanges = Partial<Pick<ClipPreset, "name" | "settings" | "logo">>;

/** What the controls show, so a correction can mark the ones it changed. */
function shown(settings: Settings): Record<string, string> {
  const look = lookOf(settings);
  const form = lookFromPreset({ settings, logo: null });
  return {
    framing: form.outputFormat, length: form.clipLength, cuts: look?.pace ?? pausesOf(settings),
    ...(look ? {
      captions: String(form.addSubtitles), color: look.captions.color, spoken: look.captions.highlight + look.captions.highlight_color, size: String(look.captions.size),
      place: String(look.captions.position), capitals: look.captions.case, title: String(look.title.show), titleSize: String(look.title.size),
    } : {}),
  };
}

function Segments<T extends string>({ value, options, labelId, onChange }: { value: T; options: readonly { id: T; label: string }[]; labelId: string; onChange: (value: T) => void }) {
  return (
    <ToggleGroup type="single" value={value} aria-labelledby={labelId} spacing={0.5} onValueChange={(next) => { if (next) onChange(next as T); }} className="max-w-full flex-wrap rounded-lg bg-muted p-[3px]">
      {options.map((option) => (
        <ToggleGroupItem key={option.id} value={option.id} className="h-7 rounded-md px-2.5 text-[13px] text-muted-foreground shadow-none hover:bg-transparent hover:text-foreground data-[state=on]:bg-control data-[state=on]:text-foreground data-[state=on]:shadow-surface dark:data-[state=on]:bg-foreground/15">{option.label}</ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

function Colors({ value, original, labelId, onChange }: { value: string; original: string; labelId: string; onChange: (value: string) => void }) {
  const t = useTranslations("styles");
  const same = (a: string, b: string) => a.toUpperCase() === b.toUpperCase();
  // The preset's own color takes the place of the one with its name. None of them moves when another is picked.
  const usual = [original, ...PALETTE.filter((color) => colorName(color) !== colorName(original))];
  // One that a correction chose.
  const colors = usual.some((color) => same(color, value)) ? usual : [...usual, value];
  return (
    <ToggleGroup type="single" value={colors.find((color) => same(color, value))} aria-labelledby={labelId} spacing={1.5} onValueChange={(next) => { if (next) onChange(next); }} className="flex-wrap">
      {colors.map((color) => (
        <ToggleGroupItem key={color} value={color} aria-label={t(`colors.${colorName(color)}`)} title={t(`colors.${colorName(color)}`)} style={{ background: color }}
          className="size-6 min-w-0 rounded-full p-0 shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--foreground)_18%,transparent)] data-[state=on]:ring-2 data-[state=on]:ring-foreground data-[state=on]:ring-offset-2 data-[state=on]:ring-offset-popover" />
      ))}
    </ToggleGroup>
  );
}

/** One setting: its name, and its control opposite. */
function Option({ label, labelId, mark, children }: { label: string; labelId: string; mark: number; children: ReactNode }) {
  return (
    <Marked mark={mark} className="flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-1.5 py-1 sm:py-0">
      <span id={labelId} className="text-sm text-muted-foreground">{label}</span>
      {children}
    </Marked>
  );
}

/**
 * Edit a preset, next to a live preview of it. Only what is touched changes; every other setting stays as it was saved.
 * `onSave` answers with what to say when it didn't work, or null.
 */
export function PresetDialog({ preset, templates, canCorrect, onSave, onDelete, onClose }: {
  preset: ClipPreset;
  templates: readonly CaptionTemplateInfo[];
  /** Claude can change it from a sentence. */
  canCorrect: boolean;
  onSave: (preset: ClipPreset, changes: PresetChanges) => Promise<string | null>;
  onDelete: (preset: ClipPreset) => Promise<boolean>;
  onClose: () => void;
}) {
  const t = useTranslations("styles");
  const tHome = useTranslations("home");
  const id = useId();
  const original = preset.settings;
  const [name, setName] = useState(preset.name);
  const [settings, setSettings] = useState(original);
  const originalLogo = parseLogo(preset.logo);
  const [logo, setLogo] = useState(originalLogo);
  /** Settings before each correction. A change by hand ends it: undoing must not take that away. */
  const [undo, setUndo] = useState<Settings[]>([]);
  const [marked, setMarked] = useState<{ rows: readonly string[]; mark: number }>({ rows: [], mark: 0 });
  const [correcting, setCorrecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const nameField = useRef<HTMLInputElement | null>(null);

  const look = lookOf(settings);
  const form = lookFromPreset({ settings, logo: null });
  const settingsChanged = !sameSettings(settings, original);
  const renamed = name.trim() !== preset.name;
  const logoChanged = !sameLogo(logo, originalLogo);
  const dirty = settingsChanged || renamed || logoChanged;
  const busy = correcting || saving;

  const edit = (next: Settings) => { setSettings(next); setUndo([]); setAsking(false); setProblem(null); };
  const brand = (next: typeof logo) => { setLogo(next); setAsking(false); setProblem(null); };
  /** Settings that come from a correction or from undoing one: say what they changed. */
  const replace = (next: Settings) => {
    const before = shown(settings), after = shown(next);
    setMarked(({ mark }) => ({ rows: Object.keys(after).filter((key) => before[key] !== after[key]), mark: mark + 1 }));
    setSettings(next);
    setAsking(false);
  };
  const mark = (row: string) => (marked.rows.includes(row) ? marked.mark : 0);
  const option = (row: string, label: string, control: (labelId: string) => ReactNode) => (
    <Option key={row} label={label} labelId={`${id}-${row}`} mark={mark(row)}>{control(`${id}-${row}`)}</Option>
  );
  const sizes = (["small", "medium", "large"] as const).map((size) => ({ id: size, label: t(`edit.sizes.${size}`) }));

  // Escape, the cross and a click outside happen by accident: with changes they ask first. Cancel never does.
  const leave = () => {
    if (saving) return;
    if (dirty && !asking) setAsking(true);
    else onClose();
  };
  const save = async () => {
    if (!dirty || !name.trim() || busy) return;
    setSaving(true);
    setProblem(await onSave(preset, { ...(renamed ? { name: name.trim() } : {}), ...(settingsChanged ? { settings } : {}), ...(logoChanged ? { logo } : {}) }));
    setSaving(false);
  };

  return (
    <>
      <Dialog open onOpenChange={(open) => { if (!open) leave(); }}>
        <DialogContent
          showCloseButton={false}
          aria-describedby={undefined}
          className="flex max-h-[calc(100dvh-2rem)] max-w-[820px] flex-col gap-0 overflow-hidden p-0"
          onOpenAutoFocus={(event) => { event.preventDefault(); const field = nameField.current; field?.focus(); field?.setSelectionRange(field.value.length, field.value.length); }}
          onCloseAutoFocus={(event) => event.preventDefault()}
        >
          <div className="flex items-center justify-between pb-1 pl-5 pr-3 pt-4 sm:pl-6">
            <DialogTitle className="font-display text-lg font-semibold tracking-tight">{t("edit.title")}</DialogTitle>
            <Button type="button" variant="ghost" size="icon-sm" aria-label={t("close")} onClick={leave} className="text-muted-foreground"><CloseIcon /></Button>
          </div>
          <div className="grid min-h-0 gap-5 overflow-y-auto px-5 pb-6 pt-3 sm:grid-cols-[minmax(0,232px)_minmax(0,1fr)] sm:gap-7 sm:px-6">
            <div className="self-start sm:sticky sm:top-0">
              <BrandedPreview logo={logo} onLogo={busy ? undefined : brand} look={previewLook(settings, templates)} whole={form.outputFormat === "vertical_fit" || form.outputFormat === "original"} captions={form.addSubtitles} busy={correcting}
                className="mx-auto aspect-[9/16] w-[132px] overflow-hidden rounded-xl sm:w-full" />
              <p className="mt-2 text-center text-xs text-muted-foreground">{t("edit.preview")}</p>
            </div>
            <div className="min-w-0">
              <label htmlFor={`${id}-name`} className="mb-1.5 block text-sm font-semibold">{t("edit.name")}</label>
              <Input ref={nameField} id={`${id}-name`} value={name} maxLength={MAX_PRESET_NAME} spellCheck={false} autoComplete="off"
                onChange={(event) => { setName(event.target.value); setAsking(false); setProblem(null); }}
                onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void save(); } }} />

              {canCorrect && (
                <div className="mt-4">
                  <CorrectWithAi settings={settings} label={t("edit.tellAi")} placeholder={t("edit.tellAi")} startOpen canUndo={undo.length > 0} onBusy={setCorrecting}
                    onCorrect={(next) => { setUndo([...undo, settings]); replace(next); }}
                    onUndo={() => { const before = undo.at(-1); if (before) { setUndo(undo.slice(0, -1)); replace(before); } }} />
                </div>
              )}

              <fieldset disabled={busy} className={cn("min-w-0 transition-opacity", busy && "pointer-events-none opacity-60")}>
                {look && (
                  <>
                    <Marked mark={mark("captions")} className="mt-4 flex min-h-8 items-center justify-between">
                      <h3 id={`${id}-captions`} className="text-sm font-semibold">{t("rows.captions")}</h3>
                      <Switch aria-labelledby={`${id}-captions`} checked={form.addSubtitles} onCheckedChange={(on) => edit({ ...settings, add_subtitles: on })} />
                    </Marked>
                    {form.addSubtitles && (
                      <>
                        {option("color", t("edit.color"), (labelId) => <Colors labelId={labelId} value={look.captions.color} original={lookOf(original)?.captions.color ?? look.captions.color} onChange={(color) => edit(changeLook(settings, { captions: { color } }))} />)}
                        {look.captions.highlight !== "none" && option("spoken", t(look.captions.highlight === "key" ? "edit.keyWord" : "edit.spokenWord"), (labelId) => (
                          <Colors labelId={labelId} value={look.captions.highlight_color} original={lookOf(original)?.captions.highlight_color ?? look.captions.highlight_color} onChange={(color) => edit(changeLook(settings, { captions: { highlight_color: color } }))} />
                        ))}
                        {option("size", t("edit.size"), (labelId) => <Segments labelId={labelId} value={captionSize(look)} options={sizes} onChange={(size) => edit(choose.captionSize(settings, original, size))} />)}
                        {option("place", t("edit.position"), (labelId) => (
                          <Segments labelId={labelId} value={placeOf(look.captions.position)} options={(["auto", "top", "middle", "bottom"] as const).map((place) => ({ id: place, label: t(`edit.places.${place}`) }))} onChange={(place) => edit(choose.place(settings, original, place))} />
                        ))}
                        {option("capitals", t("edit.capitals"), (labelId) => <Switch aria-labelledby={labelId} checked={look.captions.case === "upper"} onCheckedChange={(on) => edit(choose.capitals(settings, original, on))} />)}
                      </>
                    )}
                    <Marked mark={mark("title")} className="mt-4 flex min-h-8 items-center justify-between">
                      <h3 id={`${id}-title`} className="text-sm font-semibold">{t("rows.title")}</h3>
                      <Switch aria-labelledby={`${id}-title`} checked={look.title.show} onCheckedChange={(show) => edit(changeLook(settings, { title: { show } }))} />
                    </Marked>
                    {look.title.show && option("titleSize", t("edit.size"), (labelId) => <Segments labelId={labelId} value={titleSize(look)} options={sizes} onChange={(size) => edit(choose.titleSize(settings, original, size))} />)}
                  </>
                )}
                <div className="mb-2 mt-4 flex min-h-8 items-center justify-between">
                  <h3 id={`${id}-logo`} className="text-sm font-semibold">{tHome("logo.title")}</h3>
                  {logo && <Switch aria-labelledby={`${id}-logo`} checked={logo.enabled} onCheckedChange={(enabled) => brand({ ...logo, enabled })} />}
                </div>
                <LogoControls showSwitch={false} logo={logo} disabled={busy} onChange={brand} onRemove={() => brand(null)} />
                <h3 className="mt-4 text-sm font-semibold">{t("edit.video")}</h3>
                {option("framing", t("rows.framing"), (labelId) => (
                  <Segments labelId={labelId} value={form.outputFormat} onChange={(format) => edit({ ...settings, output_format: format })}
                    options={(["vertical", "vertical_fit", ...(["vertical_pan", "vertical_split", "original"] as const).filter((format) => format === lookFromPreset({ settings: original, logo: null }).outputFormat || format === form.outputFormat)] as const)
                      .map((format) => ({ id: format, label: format === "vertical" ? t("edit.fill") : format === "vertical_fit" ? t("edit.whole") : tHome(`framingOptions.${format}.label`) }))} />
                ))}
                {look
                  ? option("cuts", t("edit.cuts"), (labelId) => <Segments<Pace> labelId={labelId} value={look.pace} options={(["slow", "normal", "fast"] as const).map((pace) => ({ id: pace, label: t(`edit.paces.${pace}`) }))} onChange={(pace) => edit(changeLook(settings, { pace }))} />)
                  : option("cuts", t("edit.pauses"), (labelId) => <Segments labelId={labelId} value={pausesOf(settings)} options={(["keep", "cut", "tight"] as const).map((pauses) => ({ id: pauses, label: t(`edit.pauseOptions.${pauses}`) }))} onChange={(pauses) => edit(choose.pauses(settings, original, pauses))} />)}
                {option("length", t("rows.length"), (labelId) => <Segments labelId={labelId} value={form.clipLength} options={CLIP_LENGTHS.map((length) => ({ id: length, label: t(`edit.lengths.${length}`) }))} onChange={(length) => edit({ ...settings, clip_length: length })} />)}
              </fieldset>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t px-3 py-3 sm:pr-4">
            <Button type="button" variant="ghost" disabled={saving} onClick={() => setDeleting(true)} className="text-destructive hover:bg-destructive/10 hover:text-destructive dark:hover:bg-destructive/15"><TrashIcon /><span className="max-sm:sr-only">{t("edit.delete")}</span></Button>
            <p role="status" className={cn("order-first basis-full px-2 text-[13px] sm:order-none sm:min-w-0 sm:flex-1 sm:basis-0 sm:text-right", problem ? "text-destructive" : "text-muted-foreground", !problem && !asking && "max-sm:hidden")}>
              {problem ?? (asking ? t("edit.unsaved") : t("edit.keepsClips"))}
            </p>
            <Button type="button" variant="secondary" disabled={saving} onClick={onClose} className="max-sm:ml-auto">{asking ? t("edit.discard") : t("cancel")}</Button>
            <Button type="button" disabled={!dirty || !name.trim() || busy} onClick={() => void save()}>{t("edit.save")}</Button>
          </div>
        </DialogContent>
      </Dialog>
      {deleting && <DeletePresetDialog preset={preset} templates={templates} onDelete={onDelete} onClose={() => setDeleting(false)} />}
    </>
  );
}
