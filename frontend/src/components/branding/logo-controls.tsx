"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { LoadingIcon, TrashIcon, UploadIcon } from "@/components/icons";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { ApiRequestError } from "@/lib/api-error";
import { DEFAULT_LOGO_TIMING, MAX_LOGO_SECONDS, DEFAULT_LOGO, LOGO_ACCEPT, LOGO_MAX_BYTES, LOGO_OPACITY, LOGO_SIZE, LOGO_SLIDER_MAX, LOGO_SPOTS, logoUrl, uploadLogo, type LogoPlacement } from "@/lib/brand-logo";
import { cn } from "@/lib/utils";

const SPOT_NAMES = ["topLeft", "top", "topRight", "left", "center", "right", "bottomLeft", "bottom", "bottomRight"] as const;

function Share({ label, value, min, max, disabled, onChange }: { label: string; value: number; min: number; max: number; disabled?: boolean; onChange: (value: number) => void }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span className="tabular-nums">{Math.round(value * 100)}%</span>
      </div>
      <Slider aria-label={label} value={[Math.round(value * 100)]} min={min * 100} max={max * 100} step={1} disabled={disabled} onValueChange={([next]) => onChange(next / 100)} />
    </div>
  );
}

function Seconds({ label, value, disabled, onChange }: {
  label: string; value: number; disabled: boolean; onChange: (seconds: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label className="grid min-w-0 gap-1 text-xs text-muted-foreground">
      {label}
      <Input
        type="number"
        inputMode="numeric"
        min={1}
        max={MAX_LOGO_SECONDS}
        disabled={disabled}
        className="h-8 px-2 text-foreground tabular-nums"
        value={draft ?? value}
        onChange={({ currentTarget }) => {
          setDraft(currentTarget.value);
          if (currentTarget.value && currentTarget.validity.valid) onChange(currentTarget.valueAsNumber);
        }}
        onBlur={() => setDraft(null)}
      />
    </label>
  );
}

/** Upload, place, switch off or remove a show's logo. The preview is the caller's (`LogoLayer`). */
export function LogoControls({ logo, taskId, disabled = false, showSwitch = true, onChange, onRemove }: {
  logo: LogoPlacement | null;
  /** Keep the upload in this project's workspace rather than the active one. */
  taskId?: string;
  disabled?: boolean;
  /** Off when the caller has its own switch for the logo. */
  showSwitch?: boolean;
  /** `group` names the control, so dragging one slider undoes in one step. */
  onChange: (logo: LogoPlacement, group?: string) => void;
  /** Without it a logo can be switched off, not removed (the clip studio keeps it in the draft). */
  onRemove?: () => void;
}) {
  const t = useTranslations("home");
  const input = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const latest = useRef(logo);
  latest.current = logo;

  const pick = async (file: File | undefined) => {
    if (!file) return;
    if (file.type && !LOGO_ACCEPT.split(",").includes(file.type)) { toast.error(t("logo.wrongType")); return; }
    if (file.size > LOGO_MAX_BYTES) { toast.error(t("logo.tooLarge")); return; }
    setUploading(true);
    try {
      const { id } = await uploadLogo(file, taskId);
      // Replacing keeps the place and size the user chose.
      onChange({ ...(latest.current ?? DEFAULT_LOGO), id, enabled: true });
    } catch (error) {
      toast.error(error instanceof ApiRequestError && error.code === "INVALID_LOGO" ? t("logo.wrongType") : t("logo.uploadFailed"));
    } finally {
      setUploading(false);
    }
  };
  const off = disabled || !logo?.enabled;
  const timing = logo?.timing;

  return (
    <div className="space-y-4">
      <input ref={input} type="file" accept={LOGO_ACCEPT} className="hidden" aria-label={t("logo.upload")} onChange={(event) => { void pick(event.target.files?.[0]); event.target.value = ""; }} />
      {!logo ? (
        <button
          type="button"
          disabled={disabled || uploading}
          onClick={() => input.current?.click()}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => { event.preventDefault(); if (!disabled && !uploading) void pick(event.dataTransfer.files[0]); }}
          className="flex w-full flex-col items-center gap-1.5 rounded-xl bg-muted px-4 py-6 text-center transition-colors hover:bg-accent disabled:opacity-50"
        >
          {uploading ? <LoadingIcon className="size-5 animate-spin text-muted-foreground" /> : <UploadIcon className="size-5 text-muted-foreground" />}
          <span className="text-sm font-medium">{uploading ? t("logo.uploading") : t("logo.upload")}</span>
          <span className="text-xs text-muted-foreground">{t("logo.uploadHint")}</span>
        </button>
      ) : (
        <>
          <div className="flex items-center gap-3">
            <span className="flex size-12 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-stone-500 p-1.5">
              {/* eslint-disable-next-line @next/next/no-img-element -- a private image behind the session */}
              <img src={logoUrl(logo.id, taskId)} alt="" className="max-h-full max-w-full object-contain" />
            </span>
            <Button type="button" variant="outline" size="sm" disabled={disabled || uploading} onClick={() => input.current?.click()}>
              {uploading && <LoadingIcon className="animate-spin" />}{uploading ? t("logo.uploading") : t("logo.replace")}
            </Button>
            {onRemove && (
              <Button type="button" variant="ghost" size="icon-sm" disabled={disabled} aria-label={t("logo.remove")} title={t("logo.remove")} onClick={onRemove} className="text-muted-foreground">
                <TrashIcon />
              </Button>
            )}
            {showSwitch && <Switch className="ml-auto" aria-label={t("logo.show")} checked={logo.enabled} disabled={disabled} onCheckedChange={(enabled) => onChange({ ...logo, enabled })} />}
          </div>
          <div className={cn("space-y-4", !logo.enabled && "opacity-50")} inert={!logo.enabled}>
            <div className="space-y-2">
              <label className="flex items-center justify-between gap-2 text-xs font-medium">
                {t("logo.intermittent")}
                <Switch
                  checked={!!timing}
                  disabled={off}
                  onCheckedChange={(checked) => onChange({ ...logo, timing: checked ? DEFAULT_LOGO_TIMING : undefined })}
                />
              </label>
              {timing && (
                <div className="grid grid-cols-2 items-end gap-3">
                  <Seconds label={t("logo.visibleSeconds")} value={timing.show_seconds} disabled={off}
                    onChange={(show_seconds) => onChange({ ...logo, timing: { ...timing, show_seconds } }, "logo-show")} />
                  <Seconds label={t("logo.hiddenSeconds")} value={timing.hide_seconds} disabled={off}
                    onChange={(hide_seconds) => onChange({ ...logo, timing: { ...timing, hide_seconds } }, "logo-hide")} />
                </div>
              )}
            </div>
            <Share label={t("logo.size")} value={logo.size} min={LOGO_SIZE.min} max={Math.max(LOGO_SLIDER_MAX, logo.size)} disabled={off} onChange={(size) => onChange({ ...logo, size }, "logo-size")} />
            <Share label={t("logo.opacity")} value={logo.opacity} min={LOGO_OPACITY.min} max={LOGO_OPACITY.max} disabled={off} onChange={(opacity) => onChange({ ...logo, opacity }, "logo-opacity")} />
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">{t("logo.position")}</p>
              <div role="group" aria-label={t("logo.position")} className="grid w-24 grid-cols-3 gap-1">
                {LOGO_SPOTS.map((spot, index) => {
                  const active = Math.abs(logo.x - spot.x) < 0.005 && Math.abs(logo.y - spot.y) < 0.005;
                  return (
                    <button
                      key={SPOT_NAMES[index]}
                      type="button"
                      aria-label={t(`logo.spots.${SPOT_NAMES[index]}`)}
                      title={t(`logo.spots.${SPOT_NAMES[index]}`)}
                      aria-pressed={active}
                      disabled={off}
                      onClick={() => onChange({ ...logo, ...spot })}
                      className={cn("flex h-7 items-center justify-center rounded-lg transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", active ? "bg-primary" : "bg-muted hover:bg-accent")}
                    >
                      <span className={cn("size-1.5 rounded-full", active ? "bg-primary-foreground" : "bg-muted-foreground/40")} />
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
