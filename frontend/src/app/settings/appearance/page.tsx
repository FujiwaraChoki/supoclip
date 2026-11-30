"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Check, ImagePlus, Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { cn } from "@/lib/utils";

type StylePreset = {
  id: string;
  name: string;
  description: string;
  composition: "split" | "banded";
  cam_percent: number;
  headline_band_percent: number;
  game_fit: "fill" | "fit_blur";
  caption_template: string;
  badge?: string;
};

type Overlay = {
  id: string;
  name: string;
  file?: string;
  position: string;
  width_percent: number;
  opacity: number;
  data_url?: string;
};

type AppearanceSettings = {
  style_id: string;
  cam_percent: number;
  headline_band_percent: number;
  game_fit: "fill" | "fit_blur";
  overlays: Overlay[];
};

type AppearanceDocument = {
  styles: StylePreset[];
  default_style_id: string;
  settings: AppearanceSettings;
  layout: { cam_height: number; headline_band: number; hook_offset: number };
};

const POSITIONS = [
  "top_left",
  "top_center",
  "top_right",
  "middle_left",
  "center",
  "middle_right",
  "bottom_left",
  "bottom_center",
  "bottom_right",
] as const;

const MAX_OVERLAY_BYTES = 3 * 1024 * 1024;
const HOOK_OFFSET_PERCENT = (88 / 1920) * 100;

function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the file"));
    reader.readAsDataURL(file);
  });
}

/** A true-to-scale 9:16 preview of the chosen composition. */
function AppearancePreview({
  settings,
  labels,
}: {
  settings: AppearanceSettings;
  labels: { cam: string; game: string; hook: string; caption: string; summary: string };
}) {
  const cam = Math.max(0, Math.min(100, settings.cam_percent));
  const headline = Math.max(0, Math.min(100 - cam, settings.headline_band_percent));
  const game = Math.max(0, 100 - cam - headline);
  const hookTop = headline > 0 ? cam + headline / 2 : cam + HOOK_OFFSET_PERCENT;
  return (
    <div className="space-y-3">
      <div className="relative mx-auto aspect-[9/16] w-full max-w-[280px] overflow-hidden rounded-xl border bg-black shadow-sm">
        <div
          className="relative flex items-center justify-center bg-gradient-to-br from-zinc-700 via-zinc-800 to-zinc-950"
          style={{ height: `${cam}%` }}
        >
          <div className="flex flex-col items-center gap-1 text-zinc-300">
            <span className="grid size-9 place-items-center rounded-full bg-white/10 text-base">🙂</span>
            <span className="text-[10px] font-medium uppercase tracking-wide">{labels.cam}</span>
          </div>
        </div>
        {headline > 0 ? (
          <div
            className="flex items-center justify-center bg-zinc-950"
            style={{ height: `${headline}%` }}
          >
            <span className="px-2 text-center text-[10px] font-semibold leading-tight text-white">
              {labels.hook}
            </span>
          </div>
        ) : null}
        <div
          className="relative flex items-center justify-center bg-gradient-to-br from-emerald-900 via-emerald-950 to-zinc-950"
          style={{ height: `${game}%` }}
        >
          <div className="flex flex-col items-center gap-1 text-emerald-200/80">
            <span className="grid size-9 place-items-center rounded-full bg-white/10 text-base">🎮</span>
            <span className="text-[10px] font-medium uppercase tracking-wide">{labels.game}</span>
          </div>
        </div>
        {headline === 0 ? (
          <span
            className="pointer-events-none absolute inset-x-0 -translate-y-1/2 px-3 text-center text-[11px] font-extrabold uppercase leading-tight text-white drop-shadow-[0_2px_2px_rgba(0,0,0,0.9)]"
            style={{ top: `${hookTop}%` }}
          >
            {labels.hook}
          </span>
        ) : null}
        <span className="pointer-events-none absolute inset-x-0 bottom-[8%] px-3 text-center text-[10px] font-bold text-white drop-shadow-[0_2px_2px_rgba(0,0,0,0.9)]">
          {labels.caption}
        </span>
      </div>
      <p className="text-center text-xs text-muted-foreground">{labels.summary}</p>
    </div>
  );
}

export default function AppearancePage() {
  const t = useTranslations("settings.appearance");
  const [document, setDocument] = useState<AppearanceDocument | null>(null);
  const [settings, setSettings] = useState<AppearanceSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/appearance", { cache: "no-store" })
      .then(async (response) => {
        if (response.status === 401) throw new Error(t("signInRequired"));
        if (!response.ok) throw new Error(t("loadFailed"));
        return (await response.json()) as AppearanceDocument;
      })
      .then((payload) => {
        if (cancelled) return;
        setDocument(payload);
        setSettings(payload.settings);
      })
      .catch((loadError: Error) => {
        if (!cancelled) setError(loadError.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [t]);

  const activeStyle = useMemo(
    () => document?.styles.find((style) => style.id === settings?.style_id) ?? null,
    [document, settings]
  );

  const patch = useCallback((next: Partial<AppearanceSettings>) => {
    setSettings((current) => (current ? { ...current, ...next } : current));
  }, []);

  const chooseStyle = (style: StylePreset) => {
    patch({
      style_id: style.id,
      cam_percent: style.cam_percent,
      headline_band_percent: style.headline_band_percent,
      game_fit: style.game_fit,
    });
  };

  const addFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const accepted: Overlay[] = [];
    for (const file of Array.from(files)) {
      if (!/^image\/(png|jpe?g|webp)$/.test(file.type)) {
        toast.error(t("notImage", { name: file.name }));
        continue;
      }
      if (file.size > MAX_OVERLAY_BYTES) {
        toast.error(t("tooLarge", { name: file.name }));
        continue;
      }
      try {
        const dataUrl = await readAsDataUrl(file);
        accepted.push({
          id: `new_${crypto.randomUUID()}`,
          name: file.name.replace(/\.[^.]+$/, ""),
          data_url: dataUrl,
          position: "top_right",
          width_percent: 20,
          opacity: 1,
        });
      } catch {
        toast.error(t("notImage", { name: file.name }));
      }
    }
    if (accepted.length) {
      setSettings((current) =>
        current ? { ...current, overlays: [...current.overlays, ...accepted] } : current
      );
    }
    if (fileInput.current) fileInput.current.value = "";
  };

  const updateOverlay = (id: string, next: Partial<Overlay>) => {
    setSettings((current) =>
      current
        ? {
            ...current,
            overlays: current.overlays.map((overlay) =>
              overlay.id === id ? { ...overlay, ...next } : overlay
            ),
          }
        : current
    );
  };

  const removeOverlay = (id: string) => {
    setSettings((current) =>
      current
        ? { ...current, overlays: current.overlays.filter((overlay) => overlay.id !== id) }
        : current
    );
  };

  const save = async () => {
    if (!settings || saving) return;
    setSaving(true);
    try {
      const response = await fetch("/api/appearance", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(settings),
      });
      if (!response.ok) {
        const payload = (await response.json().catch(() => null)) as { detail?: string } | null;
        throw new Error(payload?.detail || t("saveFailed"));
      }
      const payload = (await response.json()) as AppearanceDocument;
      setDocument(payload);
      setSettings(payload.settings);
      toast.success(t("saved"));
    } catch (saveError) {
      toast.error(saveError instanceof Error ? saveError.message : t("saveFailed"));
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center text-muted-foreground">
        <Loader2 className="mr-2 size-4 animate-spin" /> {t("loading")}
      </div>
    );
  }

  if (error || !settings || !document) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-16 text-center text-sm text-muted-foreground">
        {error ?? t("loadFailed")}
      </div>
    );
  }

  const cam = Math.round(settings.cam_percent);
  const headline = Math.round(settings.headline_band_percent);
  const game = Math.max(0, 100 - cam - headline);

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 px-4 py-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{t("title")}</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{t("intro")}</p>
        </div>
        <Button onClick={save} disabled={saving}>
          {saving ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Check className="mr-2 size-4" />}
          {t("save")}
        </Button>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>{t("styles")}</CardTitle>
              <CardDescription>{t("stylesHint")}</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2">
              {document.styles.map((style) => {
                const selected = style.id === settings.style_id;
                return (
                  <button
                    key={style.id}
                    type="button"
                    onClick={() => chooseStyle(style)}
                    className={cn(
                      "rounded-lg border p-3 text-left transition-colors",
                      selected
                        ? "border-foreground/60 bg-muted/60 ring-1 ring-foreground/20"
                        : "hover:border-foreground/30 hover:bg-muted/30"
                    )}
                    aria-pressed={selected}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium">{style.name}</span>
                      {style.badge ? <Badge variant="secondary">{style.badge}</Badge> : null}
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">{style.description}</p>
                    <p className="mt-2 text-[11px] font-medium text-muted-foreground">
                      {t("cardRatio", {
                        cam: Math.round(style.cam_percent),
                        game: Math.round(100 - style.cam_percent - style.headline_band_percent),
                      })}
                    </p>
                  </button>
                );
              })}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t("customize")}</CardTitle>
              <CardDescription>{activeStyle?.name}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>{t("camSplit")}</Label>
                  <span className="text-xs tabular-nums text-muted-foreground">
                    {t("camSplitValue", { cam, game })}
                  </span>
                </div>
                <Slider
                  value={[settings.cam_percent]}
                  min={20}
                  max={50}
                  step={0.5}
                  onValueChange={(value) => patch({ cam_percent: value[0] })}
                  aria-label={t("camSplit")}
                />
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>{t("headlineBand")}</Label>
                  <span className="text-xs tabular-nums text-muted-foreground">
                    {t("headlineBandValue", { value: headline })}
                  </span>
                </div>
                <Slider
                  value={[settings.headline_band_percent]}
                  min={0}
                  max={15}
                  step={0.5}
                  onValueChange={(value) => patch({ headline_band_percent: value[0] })}
                  aria-label={t("headlineBand")}
                />
                <p className="text-xs text-muted-foreground">{t("headlineBandHint")}</p>
              </div>

              <div className="space-y-2">
                <Label>{t("gameFit")}</Label>
                <div className="grid gap-2 sm:grid-cols-2">
                  {(["fill", "fit_blur"] as const).map((fit) => (
                    <button
                      key={fit}
                      type="button"
                      onClick={() => patch({ game_fit: fit })}
                      className={cn(
                        "rounded-lg border p-3 text-left transition-colors",
                        settings.game_fit === fit
                          ? "border-foreground/60 bg-muted/60"
                          : "hover:border-foreground/30"
                      )}
                      aria-pressed={settings.game_fit === fit}
                    >
                      <span className="text-sm font-medium">
                        {fit === "fill" ? t("gameFitFill") : t("gameFitBlur")}
                      </span>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {fit === "fill" ? t("gameFitFillHint") : t("gameFitBlurHint")}
                      </p>
                    </button>
                  ))}
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t("overlays")}</CardTitle>
              <CardDescription>{t("overlaysHint")}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <input
                ref={fileInput}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                multiple
                className="hidden"
                onChange={(event) => void addFiles(event.target.files)}
              />
              <Button type="button" variant="outline" onClick={() => fileInput.current?.click()}>
                <ImagePlus className="mr-2 size-4" /> {t("uploadOverlay")}
              </Button>

              {settings.overlays.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("noOverlays")}</p>
              ) : (
                <ul className="space-y-3">
                  {settings.overlays.map((overlay) => (
                    <li key={overlay.id} className="rounded-lg border p-3">
                      <div className="flex items-start gap-3">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={overlay.data_url ?? `/api/appearance/overlays/${overlay.id}`}
                          alt={overlay.name}
                          className="size-14 shrink-0 rounded-md border bg-muted object-contain p-1"
                        />
                        <div className="min-w-0 flex-1 space-y-3">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-sm font-medium">{overlay.name}</span>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              className="size-7 shrink-0 text-muted-foreground hover:text-destructive"
                              onClick={() => removeOverlay(overlay.id)}
                              aria-label={t("removeOverlay")}
                            >
                              <Trash2 className="size-4" />
                            </Button>
                          </div>
                          <div className="grid gap-3 sm:grid-cols-3">
                            <div className="space-y-1">
                              <Label className="text-xs">{t("overlayPosition")}</Label>
                              <Select
                                value={overlay.position}
                                onValueChange={(value) => updateOverlay(overlay.id, { position: value })}
                              >
                                <SelectTrigger size="sm" className="w-full">
                                  <SelectValue />
                                </SelectTrigger>
                                <SelectContent>
                                  {POSITIONS.map((position) => (
                                    <SelectItem key={position} value={position}>
                                      {t(`positions.${position}`)}
                                    </SelectItem>
                                  ))}
                                </SelectContent>
                              </Select>
                            </div>
                            <div className="space-y-1">
                              <Label className="text-xs">
                                {t("overlayWidth")} · {Math.round(overlay.width_percent)}%
                              </Label>
                              <Slider
                                value={[overlay.width_percent]}
                                min={5}
                                max={100}
                                step={1}
                                onValueChange={(value) =>
                                  updateOverlay(overlay.id, { width_percent: value[0] })
                                }
                                aria-label={t("overlayWidth")}
                              />
                            </div>
                            <div className="space-y-1">
                              <Label className="text-xs">
                                {t("overlayOpacity")} · {Math.round(overlay.opacity * 100)}%
                              </Label>
                              <Slider
                                value={[overlay.opacity]}
                                min={0.1}
                                max={1}
                                step={0.05}
                                onValueChange={(value) =>
                                  updateOverlay(overlay.id, { opacity: value[0] })
                                }
                                aria-label={t("overlayOpacity")}
                              />
                            </div>
                          </div>
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="lg:sticky lg:top-6 lg:self-start">
          <Card>
            <CardHeader>
              <CardTitle>{t("preview")}</CardTitle>
            </CardHeader>
            <CardContent>
              <AppearancePreview
                settings={settings}
                labels={{
                  cam: t("previewCam"),
                  game: t("previewGame"),
                  hook: t("previewHook"),
                  caption: t("previewCaption"),
                  summary: t("previewSummary", { cam, headline, game }),
                }}
              />
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
