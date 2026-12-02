"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import {
  AlertCircle,
  ArrowLeft,
  ImagePlus,
  Loader2,
  Pencil,
  Plus,
  Stamp,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Slider } from "@/components/ui/slider";
import { useSession } from "@/lib/auth-client";
import {
  DEFAULT_CAMPAIGN_VALUES,
  WATERMARK_POSITIONS,
  watermarkPreviewStyle,
  type Campaign,
  type WatermarkPosition,
} from "@/lib/campaigns";
import { cn } from "@/lib/utils";

const MAX_LOGO_BYTES = 5 * 1024 * 1024;

export default function CampaignsPage() {
  const t = useTranslations("settings");
  const { data: session, isPending } = useSession();
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [isFetching, setIsFetching] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<Campaign | null>(null);
  const [name, setName] = useState("");
  const [position, setPosition] = useState<WatermarkPosition>(DEFAULT_CAMPAIGN_VALUES.position);
  const [opacity, setOpacity] = useState(DEFAULT_CAMPAIGN_VALUES.opacity);
  const [scalePct, setScalePct] = useState(DEFAULT_CAMPAIGN_VALUES.scale_pct);
  const [marginX, setMarginX] = useState(DEFAULT_CAMPAIGN_VALUES.margin_x);
  const [marginY, setMarginY] = useState(DEFAULT_CAMPAIGN_VALUES.margin_y);
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const objectUrlRef = useRef<string | null>(null);

  const revokeObjectUrl = () => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
  };

  useEffect(() => () => revokeObjectUrl(), []);

  const loadCampaigns = useCallback(async () => {
    setIsFetching(true);
    setError(null);
    try {
      const response = await fetch("/api/campaigns", { cache: "no-store" });
      if (!response.ok) throw new Error(t("campaigns.loadFailed"));
      const data = await response.json();
      setCampaigns(data.campaigns || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("campaigns.loadFailed"));
    } finally {
      setIsFetching(false);
    }
  }, [t]);

  useEffect(() => {
    if (session?.user?.id) void loadCampaigns();
    else if (!isPending) setIsFetching(false);
  }, [session?.user?.id, isPending, loadCampaigns]);

  const openCreate = () => {
    revokeObjectUrl();
    setEditing(null);
    setName("");
    setPosition(DEFAULT_CAMPAIGN_VALUES.position);
    setOpacity(DEFAULT_CAMPAIGN_VALUES.opacity);
    setScalePct(DEFAULT_CAMPAIGN_VALUES.scale_pct);
    setMarginX(DEFAULT_CAMPAIGN_VALUES.margin_x);
    setMarginY(DEFAULT_CAMPAIGN_VALUES.margin_y);
    setLogoFile(null);
    setPreviewUrl(null);
    setFormError(null);
    setDialogOpen(true);
  };

  const openEdit = (campaign: Campaign) => {
    revokeObjectUrl();
    setEditing(campaign);
    setName(campaign.name);
    setPosition(campaign.position);
    setOpacity(campaign.opacity);
    setScalePct(campaign.scale_pct);
    setMarginX(campaign.margin_x);
    setMarginY(campaign.margin_y);
    setLogoFile(null);
    setPreviewUrl(`${campaign.logo_url}?v=${encodeURIComponent(campaign.updated_at || campaign.id)}`);
    setFormError(null);
    setDialogOpen(true);
  };

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > MAX_LOGO_BYTES) {
      setFormError(t("campaigns.fileTooLarge"));
      return;
    }
    if (!/\.(png|webp|jpe?g)$/i.test(file.name) && !/^image\/(png|webp|jpeg)$/.test(file.type)) {
      setFormError(t("campaigns.invalidFile"));
      return;
    }
    revokeObjectUrl();
    const nextUrl = URL.createObjectURL(file);
    objectUrlRef.current = nextUrl;
    setLogoFile(file);
    setPreviewUrl(nextUrl);
    setFormError(null);
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setFormError(t("campaigns.nameRequired"));
      return;
    }
    if (!editing && !logoFile) {
      setFormError(t("campaigns.logoRequired"));
      return;
    }

    setIsSaving(true);
    setFormError(null);
    try {
      const formData = new FormData();
      formData.append("name", trimmed);
      formData.append("position", position);
      formData.append("opacity", String(opacity));
      formData.append("scale_pct", String(scalePct));
      formData.append("margin_x", String(marginX));
      formData.append("margin_y", String(marginY));
      if (logoFile) formData.append("file", logoFile);

      const url = editing ? `/api/campaigns/${encodeURIComponent(editing.id)}` : "/api/campaigns";
      const response = await fetch(url, {
        method: editing ? "PATCH" : "POST",
        body: formData,
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(payload?.detail || payload?.error || t("campaigns.saveFailed"));
      }
      setDialogOpen(false);
      revokeObjectUrl();
      toast.success(editing ? t("campaigns.updated") : t("campaigns.created"));
      await loadCampaigns();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : t("campaigns.saveFailed"));
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (campaign: Campaign) => {
    setDeletingId(campaign.id);
    setError(null);
    try {
      const response = await fetch(`/api/campaigns/${encodeURIComponent(campaign.id)}`, {
        method: "DELETE",
      });
      if (!response.ok) throw new Error(t("campaigns.deleteFailed"));
      setCampaigns((current) => current.filter((item) => item.id !== campaign.id));
      toast.success(t("campaigns.deleted"));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("campaigns.deleteFailed"));
    } finally {
      setDeletingId(null);
    }
  };

  if (isPending) {
    return (
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <Skeleton className="mb-6 h-8 w-48" />
        <Skeleton className="h-44 w-full rounded-2xl" />
      </main>
    );
  }

  if (!session?.user) {
    return (
      <main className="mx-auto max-w-md px-4 py-16 text-center">
        <h1 className="text-lg font-semibold">{t("signInRequired.title")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("campaigns.signIn")}</p>
        <Button asChild className="mt-4">
          <Link href="/sign-in">{t("signInRequired.action")}</Link>
        </Button>
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link
            href="/settings"
            className="mb-2 inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" />
            {t("title")}
          </Link>
          <h1 className="font-display text-2xl font-bold tracking-tight">{t("campaigns.title")}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{t("campaigns.intro")}</p>
        </div>
        <Button onClick={openCreate}>
          <Plus className="size-4" />
          {t("campaigns.create")}
        </Button>
      </div>

      {error && (
        <Alert className="mb-6 border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40">
          <AlertCircle className="h-4 w-4 text-red-500" />
          <AlertDescription className="text-sm text-red-700 dark:text-red-300">{error}</AlertDescription>
        </Alert>
      )}

      {isFetching ? (
        <div className="space-y-3">
          <Skeleton className="h-24 w-full rounded-2xl" />
          <Skeleton className="h-24 w-full rounded-2xl" />
        </div>
      ) : campaigns.length === 0 ? (
        <div className="rounded-2xl border bg-background p-8 text-center">
          <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-xl bg-muted">
            <Stamp className="size-5 text-muted-foreground" />
          </div>
          <h2 className="text-sm font-semibold">{t("campaigns.emptyTitle")}</h2>
          <p className="mx-auto mt-1 max-w-sm text-xs text-muted-foreground">{t("campaigns.emptyBody")}</p>
          <Button onClick={openCreate} className="mt-4" size="sm">
            <Plus className="size-4" />
            {t("campaigns.create")}
          </Button>
        </div>
      ) : (
        <div className="space-y-3">
          {campaigns.map((campaign) => (
            <div
              key={campaign.id}
              className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border bg-background p-4"
            >
              <div className="flex min-w-0 items-center gap-4">
                <div className="flex size-14 shrink-0 items-center justify-center overflow-hidden rounded-xl border bg-neutral-900/90 p-1.5">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={`${campaign.logo_url}?v=${encodeURIComponent(campaign.updated_at || campaign.id)}`}
                    alt={campaign.name}
                    className="max-h-full max-w-full object-contain"
                  />
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="truncate text-sm font-semibold">{campaign.name}</h2>
                    <Badge variant="secondary" className="text-[11px]">
                      {t(`campaigns.positions.${campaign.position}`)}
                    </Badge>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {t("campaigns.summary", {
                      size: Math.round(campaign.scale_pct * 100),
                      opacity: Math.round(campaign.opacity * 100),
                    })}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={() => openEdit(campaign)}>
                  <Pencil className="size-3.5" />
                  {t("campaigns.edit")}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={deletingId === campaign.id}
                  onClick={() => handleDelete(campaign)}
                  aria-label={t("campaigns.delete")}
                >
                  {deletingId === campaign.id ? (
                    <Loader2 className="size-4 animate-spin" />
                  ) : (
                    <Trash2 className="size-4 text-destructive" />
                  )}
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{editing ? t("campaigns.editTitle") : t("campaigns.createTitle")}</DialogTitle>
            <DialogDescription>{t("campaigns.dialogDescription")}</DialogDescription>
          </DialogHeader>

          <form onSubmit={handleSubmit} className="grid gap-6 sm:grid-cols-[1fr_200px]">
            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="campaign-name">{t("campaigns.nameLabel")}</Label>
                <Input
                  id="campaign-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder={t("campaigns.namePlaceholder")}
                  maxLength={100}
                />
              </div>

              <div className="space-y-1.5">
                <Label>{t("campaigns.logoLabel")}</Label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/webp,image/jpeg,.png,.webp,.jpg,.jpeg"
                  onChange={handleFileChange}
                  className="hidden"
                />
                <div className="flex items-center gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => fileInputRef.current?.click()}>
                    <ImagePlus className="size-4" />
                    {logoFile || editing ? t("campaigns.replaceLogo") : t("campaigns.uploadLogo")}
                  </Button>
                  <span className="truncate text-xs text-muted-foreground">
                    {logoFile ? logoFile.name : t("campaigns.logoHint")}
                  </span>
                </div>
              </div>

              <div className="space-y-1.5">
                <Label>{t("campaigns.positionLabel")}</Label>
                <div className="grid grid-cols-3 gap-1.5">
                  {WATERMARK_POSITIONS.map((pos) => (
                    <button
                      key={pos}
                      type="button"
                      onClick={() => setPosition(pos)}
                      className={cn(
                        "rounded-lg border px-2 py-1.5 text-xs font-medium transition-colors hover:bg-accent",
                        position === pos && "border-foreground bg-accent ring-1 ring-foreground",
                      )}
                    >
                      {t(`campaigns.positions.${pos}`)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <Label>{t("campaigns.sizeLabel")}</Label>
                    <span className="tabular-nums text-muted-foreground">{Math.round(scalePct * 100)}%</span>
                  </div>
                  <Slider
                    min={4}
                    max={50}
                    step={1}
                    value={[Math.round(scalePct * 100)]}
                    onValueChange={([value]) => setScalePct((value ?? 16) / 100)}
                  />
                </div>
                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <Label>{t("campaigns.opacityLabel")}</Label>
                    <span className="tabular-nums text-muted-foreground">{Math.round(opacity * 100)}%</span>
                  </div>
                  <Slider
                    min={5}
                    max={100}
                    step={5}
                    value={[Math.round(opacity * 100)]}
                    onValueChange={([value]) => setOpacity((value ?? 85) / 100)}
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <Label>{t("campaigns.marginXLabel")}</Label>
                    <span className="tabular-nums text-muted-foreground">{marginX}px</span>
                  </div>
                  <Slider
                    min={0}
                    max={240}
                    step={4}
                    value={[marginX]}
                    onValueChange={([value]) => setMarginX(value ?? 48)}
                  />
                </div>
                <div className="space-y-2">
                  <div className="flex justify-between text-xs">
                    <Label>{t("campaigns.marginYLabel")}</Label>
                    <span className="tabular-nums text-muted-foreground">{marginY}px</span>
                  </div>
                  <Slider
                    min={0}
                    max={320}
                    step={4}
                    value={[marginY]}
                    onValueChange={([value]) => setMarginY(value ?? 64)}
                  />
                </div>
              </div>

              {formError && (
                <Alert className="border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40">
                  <AlertCircle className="h-4 w-4 text-red-500" />
                  <AlertDescription className="text-xs text-red-700 dark:text-red-300">{formError}</AlertDescription>
                </Alert>
              )}
            </div>

            <div className="flex flex-col items-center">
              <span className="mb-1.5 text-xs font-medium text-muted-foreground">{t("campaigns.preview")}</span>
              <div className="relative aspect-[9/16] w-full max-w-[180px] overflow-hidden rounded-xl border bg-gradient-to-b from-neutral-800 via-neutral-900 to-black shadow-inner">
                {/* Safe-zone guides for captions & social UI buttons */}
                <div className="pointer-events-none absolute inset-x-3 top-3 bottom-10 rounded-lg border border-dashed border-white/15" />
                <div className="pointer-events-none absolute inset-x-4 bottom-5 text-center text-[9px] font-semibold tracking-wide text-white/40">
                  CAPTIONS
                </div>
                {previewUrl ? (
                  /* eslint-disable-next-line @next/next/no-img-element */
                  <img
                    src={previewUrl}
                    alt=""
                    style={watermarkPreviewStyle(position, opacity, scalePct, marginX, marginY)}
                  />
                ) : (
                  <div
                    style={watermarkPreviewStyle(position, opacity, scalePct, marginX, marginY)}
                    className="flex aspect-square items-center justify-center rounded border border-white/30 bg-white/10 text-[9px] font-bold text-white/70"
                  >
                    LOGO
                  </div>
                )}
              </div>
            </div>

            <DialogFooter className="sm:col-span-2">
              <Button type="button" variant="outline" onClick={() => setDialogOpen(false)} disabled={isSaving}>
                {t("apiKeys.cancel")}
              </Button>
              <Button type="submit" disabled={isSaving}>
                {isSaving && <Loader2 className="size-4 animate-spin" />}
                {editing ? t("campaigns.save") : t("campaigns.create")}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </main>
  );
}
