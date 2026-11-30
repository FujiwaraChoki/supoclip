"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ImagePlus,
  Loader2,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { cn } from "@/lib/utils";
import {
  clampWatermark,
  draggedPosition,
  pointerPercent,
  round,
  WATERMARK_MAX_BYTES,
  WATERMARK_MAX_ROTATION,
  WATERMARK_MIN_OPACITY,
  WATERMARK_MIN_WIDTH,
  type AppearanceDocument,
  type Watermark,
  type WatermarkSettings,
} from "@/lib/watermarks";

function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the file"));
    reader.readAsDataURL(file);
  });
}

function overlaySource(overlay: Watermark) {
  return overlay.data_url ?? `/api/appearance/overlays/${overlay.id}`;
}

function RangeControl({
  label,
  value,
  min,
  max,
  step,
  suffix = "",
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  suffix?: string;
  onChange: (value: number) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <Label>{label}</Label>
        <span className="text-xs tabular-nums text-muted-foreground">
          {value}
          {suffix}
        </span>
      </div>
      <Slider
        value={[value]}
        min={min}
        max={max}
        step={step}
        onValueChange={(next) => onChange(next[0])}
        aria-label={label}
      />
    </div>
  );
}

export default function WatermarksPage() {
  const t = useTranslations("settings.watermarks");
  const [settings, setSettings] = useState<WatermarkSettings | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const previewRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    id: string;
    offsetX: number;
    offsetY: number;
  } | null>(null);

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
        setSettings(payload.settings);
        setSelectedId(payload.settings.overlays[0]?.id ?? null);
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

  const updateOverlay = useCallback((id: string, next: Partial<Watermark>) => {
    setSettings((current) =>
      current
        ? {
            ...current,
            overlays: current.overlays.map((overlay) =>
              overlay.id === id ? { ...overlay, ...next } : overlay,
            ),
          }
        : current,
    );
  }, []);

  const addFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const accepted: Watermark[] = [];
    for (const file of Array.from(files)) {
      if (!/^image\/(png|jpe?g|webp)$/.test(file.type)) {
        toast.error(t("notImage", { name: file.name }));
        continue;
      }
      if (file.size > WATERMARK_MAX_BYTES) {
        toast.error(t("tooLarge", { name: file.name }));
        continue;
      }
      try {
        const dataUrl = await readAsDataUrl(file);
        accepted.push({
          id: `new_${crypto.randomUUID()}`,
          name: file.name.replace(/\.[^.]+$/, ""),
          data_url: dataUrl,
          position: "center",
          x_percent: 50,
          y_percent: 50,
          width_percent: 25,
          opacity: 1,
          rotation: 0,
        });
      } catch {
        toast.error(t("notImage", { name: file.name }));
      }
    }
    if (accepted.length) {
      setSettings((current) =>
        current
          ? { ...current, overlays: [...current.overlays, ...accepted] }
          : current,
      );
      setSelectedId(accepted[0].id);
    }
    if (fileInput.current) fileInput.current.value = "";
  };

  const removeOverlay = (id: string) => {
    if (!settings) return;
    const overlays = settings.overlays.filter((overlay) => overlay.id !== id);
    setSettings({ ...settings, overlays });
    if (selectedId === id) setSelectedId(overlays[0]?.id ?? null);
  };

  const moveOverlay = (index: number, delta: number) => {
    setSettings((current) => {
      if (!current) return current;
      const target = index + delta;
      if (target < 0 || target >= current.overlays.length) return current;
      const overlays = [...current.overlays];
      const [item] = overlays.splice(index, 1);
      overlays.splice(target, 0, item);
      return { ...current, overlays };
    });
  };

  const startDrag = (
    event: React.PointerEvent<HTMLButtonElement>,
    overlay: Watermark,
  ) => {
    const preview = previewRef.current;
    if (!preview) return;
    event.preventDefault();
    const pointer = pointerPercent(event, preview.getBoundingClientRect());
    dragRef.current = {
      id: overlay.id,
      offsetX: pointer.x - overlay.x_percent,
      offsetY: pointer.y - overlay.y_percent,
    };
    setSelectedId(overlay.id);
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const moveDrag = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    const preview = previewRef.current;
    if (!drag || !preview) return;
    const next = draggedPosition(event, preview.getBoundingClientRect(), {
      x: drag.offsetX,
      y: drag.offsetY,
    });
    updateOverlay(drag.id, { x_percent: next.x, y_percent: next.y });
  };

  const endDrag = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    dragRef.current = null;
  };

  const save = async () => {
    if (!settings || saving) return;
    setSaving(true);
    try {
      const response = await fetch("/api/appearance", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...settings,
          overlays: settings.overlays.map(clampWatermark),
        }),
      });
      if (!response.ok) {
        const payload = (await response.json().catch(() => null)) as
          | { detail?: string }
          | null;
        throw new Error(payload?.detail || t("saveFailed"));
      }
      const payload = (await response.json()) as AppearanceDocument;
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

  if (error || !settings) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-16 text-center text-sm text-muted-foreground">
        {error ?? t("loadFailed")}
      </div>
    );
  }

  const selected = settings.overlays.find((overlay) => overlay.id === selectedId) ?? null;
  const overlays = settings.overlays;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 px-4 py-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{t("title")}</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{t("intro")}</p>
        </div>
        <Button onClick={save} disabled={saving}>
          {saving ? (
            <Loader2 className="mr-2 size-4 animate-spin" />
          ) : (
            <Check className="mr-2 size-4" />
          )}
          {t("save")}
        </Button>
      </div>

      <p className="rounded-lg border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
        {t("appliesToDownloads")}
      </p>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>{t("preview")}</CardTitle>
              <CardDescription>{t("previewHint")}</CardDescription>
            </CardHeader>
            <CardContent>
              <div
                ref={previewRef}
                className="relative mx-auto aspect-[9/16] w-full max-w-[300px] touch-none select-none overflow-hidden rounded-xl border bg-gradient-to-br from-zinc-700 via-zinc-900 to-black shadow-sm"
              >
                <div
                  className="pointer-events-none absolute inset-0 opacity-30"
                  style={{
                    backgroundImage:
                      "linear-gradient(rgba(255,255,255,0.12) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.12) 1px, transparent 1px)",
                    backgroundSize: "12.5% 7.03%",
                  }}
                />
                <span className="pointer-events-none absolute bottom-2 right-2 rounded bg-black/50 px-1.5 py-0.5 text-[10px] font-medium text-white/70">
                  1080 × 1920
                </span>
                {overlays.length === 0 ? (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 px-6 text-center text-xs text-white/60">
                    <ImagePlus className="size-6" />
                    <span>{t("empty")}</span>
                  </div>
                ) : null}
                {overlays.map((overlay) => {
                  const active = overlay.id === selectedId;
                  return (
                    <button
                      key={overlay.id}
                      type="button"
                      onPointerDown={(event) => startDrag(event, overlay)}
                      onPointerMove={moveDrag}
                      onPointerUp={endDrag}
                      onPointerCancel={endDrag}
                      aria-label={overlay.name}
                      aria-pressed={active}
                      className={cn(
                        "absolute cursor-grab touch-none rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80",
                        active && "ring-2 ring-brand",
                      )}
                      style={{
                        left: `${overlay.x_percent}%`,
                        top: `${overlay.y_percent}%`,
                        width: `${overlay.width_percent}%`,
                        opacity: overlay.opacity,
                        transform: `translate(-50%, -50%) rotate(${overlay.rotation}deg)`,
                      }}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={overlaySource(overlay)}
                        alt=""
                        draggable={false}
                        className="pointer-events-none block h-auto w-full"
                      />
                    </button>
                  );
                })}
              </div>
              <p className="mt-3 text-center text-xs text-muted-foreground">{t("dragHint")}</p>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t("layers")}</CardTitle>
              <CardDescription>{t("layersHint")}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <input
                ref={fileInput}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                multiple
                className="hidden"
                onChange={(event) => void addFiles(event.target.files)}
              />
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => fileInput.current?.click()}
                >
                  <ImagePlus className="mr-2 size-4" /> {t("upload")}
                </Button>
                <span className="text-xs text-muted-foreground">{t("uploadHint")}</span>
              </div>

              {overlays.length === 0 ? (
                <div className="rounded-lg border border-dashed px-4 py-8 text-center">
                  <p className="text-sm font-medium">{t("empty")}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{t("emptyHint")}</p>
                </div>
              ) : (
                <ul className="space-y-2">
                  {overlays.map((overlay, index) => {
                    const active = overlay.id === selectedId;
                    return (
                      <li key={overlay.id}>
                        <div
                          className={cn(
                            "flex items-center gap-2 rounded-lg border p-2 transition-colors",
                            active ? "border-foreground/60 bg-muted/60" : "hover:bg-muted/30",
                          )}
                        >
                          <button
                            type="button"
                            onClick={() => setSelectedId(overlay.id)}
                            className="flex min-w-0 flex-1 items-center gap-3 text-left"
                            aria-pressed={active}
                          >
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img
                              src={overlaySource(overlay)}
                              alt=""
                              className="size-10 shrink-0 rounded border bg-muted object-contain p-0.5"
                            />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-sm font-medium">
                                {overlay.name}
                              </span>
                              <span className="block text-[11px] tabular-nums text-muted-foreground">
                                {Math.round(overlay.width_percent)}% ·{" "}
                                {Math.round(overlay.opacity * 100)}% ·{" "}
                                {Math.round(overlay.rotation)}°
                              </span>
                            </span>
                          </button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-7 shrink-0"
                            onClick={() => moveOverlay(index, 1)}
                            disabled={index === overlays.length - 1}
                            aria-label={t("bringForward")}
                          >
                            <ArrowUp className="size-4" />
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-7 shrink-0"
                            onClick={() => moveOverlay(index, -1)}
                            disabled={index === 0}
                            aria-label={t("sendBackward")}
                          >
                            <ArrowDown className="size-4" />
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-7 shrink-0 text-muted-foreground hover:text-destructive"
                            onClick={() => removeOverlay(overlay.id)}
                            aria-label={t("remove")}
                          >
                            <Trash2 className="size-4" />
                          </Button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="lg:sticky lg:top-6 lg:self-start">
          <Card>
            <CardHeader>
              <CardTitle>{t("selected")}</CardTitle>
              <CardDescription>
                {selected ? selected.name : t("noSelection")}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              {selected ? (
                <>
                  <div className="space-y-2">
                    <Label htmlFor="watermark-name">{t("name")}</Label>
                    <Input
                      id="watermark-name"
                      value={selected.name}
                      maxLength={80}
                      onChange={(event) =>
                        updateOverlay(selected.id, { name: event.target.value })
                      }
                    />
                  </div>
                  <RangeControl
                    label={t("positionX")}
                    value={round(selected.x_percent, 1)}
                    min={0}
                    max={100}
                    step={0.5}
                    suffix="%"
                    onChange={(value) =>
                      updateOverlay(selected.id, { x_percent: value })
                    }
                  />
                  <RangeControl
                    label={t("positionY")}
                    value={round(selected.y_percent, 1)}
                    min={0}
                    max={100}
                    step={0.5}
                    suffix="%"
                    onChange={(value) =>
                      updateOverlay(selected.id, { y_percent: value })
                    }
                  />
                  <RangeControl
                    label={t("size")}
                    value={round(selected.width_percent, 1)}
                    min={WATERMARK_MIN_WIDTH}
                    max={100}
                    step={1}
                    suffix="%"
                    onChange={(value) =>
                      updateOverlay(selected.id, { width_percent: value })
                    }
                  />
                  <RangeControl
                    label={t("opacity")}
                    value={Math.round(selected.opacity * 100)}
                    min={Math.round(WATERMARK_MIN_OPACITY * 100)}
                    max={100}
                    step={1}
                    suffix="%"
                    onChange={(value) =>
                      updateOverlay(selected.id, { opacity: value / 100 })
                    }
                  />
                  <RangeControl
                    label={t("rotation")}
                    value={round(selected.rotation, 1)}
                    min={-WATERMARK_MAX_ROTATION}
                    max={WATERMARK_MAX_ROTATION}
                    step={1}
                    suffix="°"
                    onChange={(value) =>
                      updateOverlay(selected.id, { rotation: value })
                    }
                  />
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        updateOverlay(selected.id, { x_percent: 50, y_percent: 50 })
                      }
                    >
                      <RotateCcw className="mr-2 size-4" /> {t("center")}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="text-destructive hover:text-destructive"
                      onClick={() => removeOverlay(selected.id)}
                    >
                      <Trash2 className="mr-2 size-4" /> {t("remove")}
                    </Button>
                  </div>
                </>
              ) : (
                <p className="text-sm text-muted-foreground">{t("noSelection")}</p>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
