"use client";

import { CalendarDays, Loader2, Pencil } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { dailySlot } from "@/lib/creator-tools";
import type { SocialConnection, SocialPost, SocialProviderStatus } from "@/lib/social";

type Clip = { id: string; clip_order: number; hook_title?: string | null; has_unapplied_edits?: boolean };

interface Props {
  taskId: string;
  clips: Clip[];
  accounts: SocialConnection[];
  providers: SocialProviderStatus[];
  posts: SocialPost[];
  reload: () => Promise<void>;
  exported: boolean;
}

function localTime(day: Date) {
  return new Date(day.getTime() - day.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function tomorrow() {
  const day = new Date();
  day.setDate(day.getDate() + 1);
  day.setHours(12, 0, 0, 0);
  return localTime(day);
}

export function DailyPlanner({ taskId, clips, accounts, providers, posts, reload, exported }: Props) {
  const t = useTranslations("common.creator");
  const social = useTranslations("social");
  const [open, setOpen] = useState(false);
  const locale = useLocale();
  const common = useTranslations("common");
  const [ready, setReady] = useState<Set<string> | null>(null);
  const [loadError, setLoadError] = useState(false);

  // The task page can stay open while another tab edits clips. Fetch the current
  // annotated list on each open and never schedule from an unverified snapshot.
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void fetch(`/api/tasks/${taskId}/clips`, { cache: "no-store", signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error();
        const { clips }: { clips: Clip[] } = await response.json();
        if (!controller.signal.aborted) setReady(new Set(clips.filter(c => !c.has_unapplied_edits).map(c => c.id)));
      })
      .catch(() => { if (!controller.signal.aborted) setLoadError(true); });
    return () => controller.abort();
  }, [open, taskId]);

  const show = useCallback(() => {
    setReady(null);
    setLoadError(false);
    setOpen(true);
  }, []);
  const [start, setStart] = useState(tomorrow);
  const [account, setAccount] = useState("");
  const [privacy, setPrivacy] = useState("");
  const [titles, setTitles] = useState<Record<string, string>>({});
  const [omit, setOmit] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const [submitted, setSubmitted] = useState<string[]>([]);
  const [uncertain, setUncertain] = useState(false);
  // TikTok requires a separate per-post privacy review in the individual publisher.
  const available = accounts.filter(a => a.status === "active" && a.provider !== "tiktok"
    && providers.some(p => p.provider === a.provider && p.configured));
  const selected = available.find(a => a.id === account) ?? available[0];
  const provider = providers.find(p => p.provider === selected?.provider);
  const levels = provider?.supported_privacy_levels ?? [];
  const visibility = levels.find(level => level === privacy);
  const eligible = clips.filter(c => ready?.has(c.id) && !submitted.includes(c.id)
    && !posts.some(p => p.clip_id === c.id && p.social_account_id === selected?.id && !["failed", "cancelled"].includes(p.status)));
  const chosen = eligible.filter(c => !omit.includes(c.id));
  const title = (clip: Clip) => titles[clip.id] ?? (clip.hook_title || social("clipFallback", { order: clip.clip_order })).slice(0, 100);
  const plan = chosen.map((clip, index) => ({ clip, slot: dailySlot(start, index), title: title(clip).trim() }));

  const suggested = useRef(false);
  const canSuggest = exported && !!selected && clips.some(c => !c.has_unapplied_edits && !posts.some(p => p.clip_id === c.id));
  useEffect(() => {
    if (canSuggest && !suggested.current) {
      suggested.current = true;
      toast(t("planRest"), { action: { label: t("plan"), onClick: show } });
    }
  }, [canSuggest, show, t]);

  async function schedule() {
    if (submitting.current || uncertain || !visibility || !selected || !plan.length) return;
    if (plan.some(p => !p.title || !p.slot || p.slot.getTime() <= Date.now() + 60000)) {
      toast.error(t("invalidTime"));
      return;
    }
    submitting.current = true;
    setBusy(true);
    let count = 0;
    try {
      for (const item of plan) {
        const response = await fetch("/api/social/posts", {
          method: "POST", headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(30000),
          body: JSON.stringify({
            task_id: taskId, clip_id: item.clip.id, social_account_id: selected.id,
            title: item.title, caption: item.title, privacy_level: visibility, hashtags: [],
            scheduled_for: item.slot!.toISOString(), schedule_only: true,
          }),
        });
        if (!response.ok && response.status < 500 && response.status !== 408) {
          toast.error(t("partial", { n: count }));
          return;
        }
        const post = response.ok && (await response.json()).post;
        if (!post?.id || post.status !== "scheduled") throw new Error("Unconfirmed");
        count++;
      }
      toast.success(t("scheduled", { n: count }), { action: { label: t("calendar"), onClick: () => window.location.assign("/calendar") } });
      setOpen(false);
    } catch {
      setUncertain(true);
    } finally {
      if (count) {
        setSubmitted(previous => [...previous, ...plan.slice(0, count).map(item => item.clip.id)]);
        const next = plan[count]?.slot;
        if (next) setStart(localTime(next));
      }
      await reload().catch(() => {});
      submitting.current = false;
      setBusy(false);
    }
  }

  if (!open && !providers.some(p => p.configured && p.provider !== "tiktok")) return null;
  const skipped = ready && clips.some(clip => !ready.has(clip.id));
  const unavailable = !visibility || !chosen.length || busy;
  return <>
    <Button size="sm" variant={exported ? "default" : "outline"} onClick={show}>
      <CalendarDays />{t("plan")}
    </Button>
    <Dialog open={open} onOpenChange={value => { if (!busy) setOpen(value); }}>
      <DialogContent className="flex max-h-[92dvh] max-w-lg flex-col gap-0 overflow-hidden rounded-2xl p-0" data-ph-no-capture>
        <DialogHeader className="px-5 pb-4 pt-5 sm:px-6">
          <DialogTitle className="flex items-center gap-2 pr-7 text-xl"><CalendarDays className="size-5 text-brand" />{t("plan")}</DialogTitle>
          <DialogDescription className="text-[13px]">{t("daily")}</DialogDescription>
        </DialogHeader>
        {uncertain ? <p className="px-5 pb-6 text-sm" role="alert">{t("uncertain")} <Link className="underline" href="/calendar">{t("calendar")}</Link></p> :
          !selected ? <Button asChild className="mx-5 mb-5"><Link href="/settings/social">{t("connect")}</Link></Button> :
          loadError ? <p className="px-5 pb-6 text-sm" role="alert">{t("failed")}</p> :
          !ready ? <p className="flex gap-2 px-5 pb-6 text-sm" role="status"><Loader2 className="size-4 animate-spin" />{common("loading")}</p> : <>
          <fieldset disabled={busy} className="min-h-0 min-w-0 space-y-4 overflow-y-auto px-5 pb-3 text-sm sm:px-6">
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="min-w-0 text-xs font-medium">{t("account")}
                <select className="mt-1.5 block h-10 w-full truncate rounded-lg border bg-background px-2 text-sm" value={selected.id}
                  onChange={e => { setAccount(e.target.value); setPrivacy(""); setOmit([]); setSubmitted([]); }}>
                  {available.map(a => <option key={a.id} value={a.id}>{a.provider === "youtube" ? "YouTube" : "Instagram"} · {a.display_name || a.username}</option>)}
                </select>
              </label>
              <label className="min-w-0 text-xs font-medium">{t("visibility")}
                <select className="mt-1.5 block h-10 w-full truncate rounded-lg border bg-background px-2 text-sm" aria-label={t("visibility")} value={privacy} onChange={e => setPrivacy(e.target.value)}>
                  <option value="" disabled>—</option>
                  {levels.map(level => <option key={level} value={level}>{social(`privacy.${level}`)}</option>)}
                </select>
              </label>
            </div>
            <label className="block text-xs font-medium">
              <span className="flex flex-wrap items-center justify-between gap-1">{t("start")}<span className="font-normal text-muted-foreground">{Intl.DateTimeFormat().resolvedOptions().timeZone}</span></span>
              <Input className="mt-1.5 block h-10 min-w-0 rounded-lg" type="datetime-local" value={start} onChange={e => setStart(e.target.value)} />
            </label>
            {skipped && <Link className="block text-xs text-muted-foreground underline" href={`/tasks/${taskId}/edit`}>{t("draft")}</Link>}
            {!eligible.length && !skipped && <p className="py-2 text-sm text-muted-foreground">{t("none")} <Link className="underline" href="/calendar">{t("calendar")}</Link></p>}
            <div className="divide-y border-t">
              {eligible.map(clip => {
                const line = plan.find(item => item.clip === clip);
                return <div key={clip.id} className="flex items-center gap-3 py-2">
                  <Checkbox disabled={busy} className="size-5 rounded-md" aria-label={title(clip)} checked={!!line} onCheckedChange={checked => setOmit(prev => checked ? prev.filter(id => id !== clip.id) : [...prev, clip.id])} />
                  <div className="min-w-0 flex-1">
                    <span className="block text-xs text-muted-foreground">{line?.slot?.toLocaleString(locale, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) ?? "—"}</span>
                    <label className="flex items-center gap-2">
                      <input className="min-w-0 flex-1 bg-transparent py-1 font-medium disabled:text-muted-foreground disabled:line-through" disabled={!line} maxLength={100} aria-label={social("title")} value={title(clip)}
                        onChange={e => setTitles({ ...titles, [clip.id]: e.target.value })} />
                      {line && <Pencil className="size-3.5 text-muted-foreground" />}
                    </label>
                  </div>
                </div>;
              })}
            </div>
          </fieldset>
          {!!eligible.length && <div className="border-t px-5 py-4 sm:px-6">
            <Button className="h-10 w-full" disabled={unavailable} onClick={() => void schedule()}>
              {busy && <Loader2 className="animate-spin" />}{t("confirm", { n: chosen.length })}
            </Button>
          </div>}
        </>}
      </DialogContent>
    </Dialog>
  </>;
}
