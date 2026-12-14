"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Check, ChevronDown, Clapperboard, Loader2, Radio, SlidersHorizontal, TrendingUp, WandSparkles, X } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { toast } from "sonner";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { creatorRequest } from "@/lib/creator-tools";
import { trackEvent } from "@/lib/analytics";
import { useSession } from "@/lib/auth-client";

type Workspace = {
  variant: "tools" | "control";
  latest?: { id: string; title: string; clips: number };
  preferred?: string;
  top?: { task_id: string; title: string; views: number; total: number; hook_type?: string };
  uploads: { id: string; title: string; video: string }[];
  can_mail: boolean;
  prefs?: { channel?: string; channel_name?: string; automatic: boolean; budget: number; clip_limit: number; spent: number; reminders: boolean; feed_error: boolean };
};

export function styleLink(id: string) {
  return `/?mode=manual&style=${encodeURIComponent(id)}`;
}

export function useCreatorWorkspace(surface: "home" | "project" | "settings", enabled = true) {
  const { data: session } = useSession();
  const uid = session?.user?.id;
  const { data, refetch } = useQuery({
    queryKey: ["creator-home", uid], enabled: enabled && !!uid,
    queryFn: () => creatorRequest<Workspace>("home"), retry: false,
  });
  const variant = enabled && data?.variant;
  useEffect(() => {
    if (variant && surface !== "settings") trackEvent("creator_tools_shown", { variant, surface });
  }, [variant, surface, uid]);
  if (variant !== "tools" || !data || !Array.isArray(data.uploads)) return null;
  return { ...data, refetch };
}

type Tools = NonNullable<ReturnType<typeof useCreatorWorkspace>>;
type StyleAction = { onStyle?: (id: string) => void; disabled?: boolean };

export function ProjectEmails() {
  const workspace = useCreatorWorkspace("settings");
  const t = useTranslations("common.creator");
  const [saving, setSaving] = useState(false);
  if (!workspace?.can_mail && !workspace?.prefs?.reminders) return null;
  async function toggle(enabled: boolean) {
    setSaving(true);
    try {
      await creatorRequest("action", { action: enabled ? "enable" : "disable" });
      await workspace?.refetch();
      toast.success(t("saved"));
    } catch {
      toast.error(t("failed"));
    } finally {
      setSaving(false);
    }
  }
  return <div className="flex items-center justify-between gap-4 border-t pt-4">
    <Label htmlFor="project-emails" className="flex-col items-start gap-0.5">
      <span className="text-sm font-medium">{t("reminders")}</span>
      <span className="text-xs font-normal text-muted-foreground">{t("emails")}</span>
    </Label>
    <Switch id="project-emails" disabled={saving} checked={!!workspace.prefs?.reminders} onCheckedChange={toggle} />
  </div>;
}

export function PerformanceSummary({ top, onStyle, disabled }: StyleAction & { top: NonNullable<Workspace["top"]> }) {
  const t = useTranslations("common.creator");
  const [open, setOpen] = useState(false);
  return <Popover open={open} onOpenChange={setOpen}>
    <PopoverTrigger asChild>
      <button className="inline-flex min-h-8 items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground">
        <TrendingUp className="size-4 text-brand" />{t("views", { n: Number(top.total) })}<ChevronDown className="size-3" />
      </button>
    </PopoverTrigger>
    <PopoverContent className="w-80 max-w-[calc(100vw-2rem)] space-y-3 rounded-2xl" data-ph-no-capture>
      <Link href="/analytics" className="flex items-center justify-between text-xs font-semibold text-muted-foreground hover:text-foreground">
        {t("views", { n: Number(top.total) })}<ArrowUpRight className="size-4" />
      </Link>
      <div className="border-t pt-3">
        <p className="text-xs text-muted-foreground">{t("best", { n: Number(top.views) })}</p>
        <Link href={`/tasks/${top.task_id}`} className="mt-1 line-clamp-2 text-base font-semibold hover:underline">{top.title}</Link>
      </div>
      {top.hook_type && <p className="text-sm text-muted-foreground">{t("hook", { hook: top.hook_type.replaceAll("_", " ") })}</p>}
      {onStyle ? <Button disabled={disabled} className="w-full" onClick={() => { setOpen(false); onStyle(top.task_id); }}>{t("more")}</Button>
        : <Button asChild className="w-full"><a href={styleLink(top.task_id)}>{t("more")}</a></Button>}
    </PopoverContent>
  </Popover>;
}

export function CreatorTools({ workspace, onStyle, applied, disabled }: StyleAction & {
  workspace: Tools;
  applied?: { id: string; undo: () => void } | null;
}) {
  const t = useTranslations("common.creator");
  const [open, setOpen] = useState(false);
  const { latest, preferred, top, uploads, prefs } = workspace;
  if (!latest && !prefs?.channel) return null;
  const style = preferred ?? latest?.id;
  const label = t(preferred ? "favorite" : "reuse");
  const action = "inline-flex min-h-9 items-center justify-center gap-2 rounded-full border bg-background px-3 text-xs font-medium hover:bg-accent disabled:opacity-60";
  return <div className="flex flex-wrap items-center justify-center gap-2">
    {!onStyle && latest && <Link href={`/tasks/${latest.id}`} className={action}><Clapperboard className="size-4" />{t("resume")}</Link>}
    {applied ? <button type="button" className={action} disabled={disabled} onClick={applied.undo} aria-label={t("undoStyle")}>
      <Check className="size-4 text-brand" />{t("applied")}<X className="size-3.5" />
    </button> : style && (onStyle ?
      <button type="button" className={action} disabled={disabled} onClick={() => onStyle(style)}><WandSparkles className="size-4" />{label}</button>
      : <a href={styleLink(style)} className={action}><WandSparkles className="size-4" />{label}</a>)}
    <button type="button" className={action} onClick={() => setOpen(true)}>
      <Radio className="size-4" />{t(prefs?.channel ? "manage" : "watch")}
      {uploads.length > 0 && <span className="rounded-full bg-primary px-1.5 text-xs text-primary-foreground">{uploads.length}</span>}
    </button>
    {!onStyle && top && <PerformanceSummary top={top} />}
    <ChannelDialog workspace={workspace} open={open} onOpenChange={setOpen} />
  </div>;
}

export function ChannelDialog({ workspace, open, onOpenChange, taskId }: {
  workspace: Tools; open: boolean; onOpenChange: (open: boolean) => void; taskId?: string;
}) {
  const { latest, preferred, uploads, prefs, refetch } = workspace;
  const style = taskId ?? preferred ?? latest?.id;
  const t = useTranslations("common.creator");
  const common = useTranslations("common");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [automatic, setAutomatic] = useState(false);
  const [useStyle, setUseStyle] = useState(true);
  const [limits, setLimits] = useState({ clips: "3", budget: "60" });
  const [editing, setEditing] = useState(false);
  const [stopping, setStopping] = useState(false);
  const close = () => {
    setEditing(false);
    setStopping(false);
    setError("");
    setAutomatic(false);
    setUseStyle(true);
    setLimits({ clips: "3", budget: "60" });
    onOpenChange(false);
  };

  async function change(path: string, body: { action?: string; [key: string]: unknown }) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await creatorRequest<{ task_id?: string }>(path, body);
      if (result.task_id) {
        window.location.assign(`/tasks/${result.task_id}`);
        return;
      }
      await refetch();
      if (body.action !== "skip") {
        close();
        toast.success(t("saved"));
      }
    } catch (error) {
      const status = error instanceof Error ? error.message : "";
      setError(t(status === "422" && path === "channel" ? "invalid" : status === "409" || status === "402" ? "limit" : "failed"));
    } finally {
      setBusy(false);
    }
  }
  return <Dialog open={open} onOpenChange={value => { if (!value && !busy) close(); }}>
    <DialogContent className="max-h-[90dvh] max-w-md gap-5 overflow-y-auto rounded-2xl p-5 sm:p-6" data-ph-no-capture>
      <DialogHeader className="pr-5">
        <DialogTitle className="flex items-center gap-2.5 text-xl"><Radio className="size-5 text-brand" />{t(prefs?.channel ? "manage" : "watch")}</DialogTitle>
        <DialogDescription>{t(prefs?.channel ? prefs.automatic ? "auto" : "review" : "intro")}</DialogDescription>
      </DialogHeader>
      {prefs?.channel && !editing ? <>
        <div className="space-y-2 rounded-xl bg-muted/60 p-4 text-sm">
          <a className="flex items-center gap-2 font-medium hover:underline" href={`https://www.youtube.com/channel/${prefs.channel}`} target="_blank" rel="noreferrer">
            <span className="truncate">{prefs.channel_name || "YouTube"}</span><ArrowUpRight className="size-3.5 shrink-0" />
          </a>
          <p className="text-xs text-muted-foreground">{t("max", { n: prefs.clip_limit })} · {t("spent", { n: prefs.spent, total: prefs.budget })}</p>
          <div className="h-1 overflow-hidden rounded-full bg-border"><div className="h-full bg-brand" style={{ width: Math.min(100, 100 * prefs.spent / prefs.budget) + "%" }} /></div>
        </div>
        <Button variant="outline" disabled={busy} onClick={() => {
          setAutomatic(prefs.automatic);
          setLimits({ clips: String(prefs.clip_limit), budget: String(prefs.budget) });
          setError("");
          setStopping(false);
          setEditing(true);
        }}><SlidersHorizontal />{t("editLimits")}</Button>
        {prefs.feed_error ? <p role="alert">{t("feedError")}</p> : !uploads.length && <p className="py-3 text-center text-sm text-muted-foreground">{t("empty")}</p>}
        {uploads.map(item => <div key={item.id} className="space-y-2 border-t pt-3">
          <a className="block text-sm font-medium hover:underline" href={`https://www.youtube.com/watch?v=${item.video}`} target="_blank" rel="noreferrer">{item.title} ↗</a>
          <Button size="sm" disabled={busy} onClick={() => void change("action", { action: "approve", id: item.id })}>{t("approve")}</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => void change("action", { action: "skip", id: item.id })}>{t("skip")}</Button>
        </div>)}
        {stopping ? <div className="space-y-3 border-t pt-4">
          <p className="text-sm">{t("stop")}</p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" disabled={busy} onClick={() => setStopping(false)}>{common("cancel")}</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void change("action", { action: "stop" })}>{t("unfollow")}</Button>
          </div>
        </div> : <Button variant="ghost" className="text-muted-foreground" onClick={() => setStopping(true)}>{t("unfollow")}</Button>}
      </> : <form className="space-y-4 text-sm" onSubmit={event => {
        event.preventDefault();
        const options = { clips: Number(limits.clips), budget: Number(limits.budget), automatic };
        if (editing) void change("limits", { ...options, channel: prefs?.channel });
        else void change("channel", { ...options, channel: new FormData(event.currentTarget).get("channel"), style: useStyle ? style : null });
      }}>
        {editing ? <p className="truncate font-medium">{prefs?.channel_name || "YouTube"}</p> : <label className="block font-medium">{t("channel")}<Input className="mt-2 h-11" name="channel" required maxLength={180} placeholder="youtube.com/@…" /></label>}
        <div className="divide-y rounded-xl border px-3.5">
          <label className="flex items-center justify-between gap-3 py-3 font-medium">
            {t("auto")}<Switch checked={automatic} onCheckedChange={setAutomatic} />
          </label>
          {automatic && <p className="py-3 text-xs leading-relaxed text-muted-foreground">{t("consent")}</p>}
          <details className="group" open={editing || undefined}>
            <summary aria-label={t(editing ? "editLimits" : "update")} className="flex cursor-pointer list-none items-center gap-2 py-3 text-xs text-muted-foreground hover:text-foreground">
              <SlidersHorizontal className="size-4" />{t("max", { n: Number(limits.clips) })} · {t("monthly", { n: Number(limits.budget) })}
              <ChevronDown className="ml-auto size-4 group-open:rotate-180" />
            </summary>
            <div className="grid grid-cols-2 gap-3 pb-3 text-xs">
              <label>{t("cap")}<Input className="mt-1.5" type="number" required min={1} max={10} value={limits.clips} onChange={e => setLimits({ ...limits, clips: e.target.value })} /></label>
              <label>{t("budget")}<Input className="mt-1.5" type="number" min={1} max={10000} required value={limits.budget} onChange={e => setLimits({ ...limits, budget: e.target.value })} /></label>
              {!editing && style && <label className="col-span-2 flex items-center justify-between gap-3 py-1 text-sm">{t(taskId || !preferred ? "reuse" : "favorite")}<Switch checked={useStyle} onCheckedChange={setUseStyle} /></label>}
            </div>
          </details>
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex gap-2">
          {editing && <Button type="button" variant="ghost" className="h-10" disabled={busy} onClick={() => { setEditing(false); setError(""); }}>{common("cancel")}</Button>}
          <Button className="h-10 flex-1" disabled={busy}>{busy && <Loader2 className="animate-spin" />}{editing ? common("save") : t("watch")}</Button>
        </div>
      </form>}
      {prefs?.channel && !editing && error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </DialogContent>
  </Dialog>;
}
