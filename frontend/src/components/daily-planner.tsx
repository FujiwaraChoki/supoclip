"use client";

import { CalendarDays } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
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
  const eligible = clips.filter(c => !c.has_unapplied_edits && !submitted.includes(c.id)
    && !posts.some(p => p.clip_id === c.id && p.social_account_id === selected?.id && !["failed", "cancelled"].includes(p.status)));
  const chosen = eligible.filter(c => !omit.includes(c.id));
  const title = (clip: Clip) => titles[clip.id] ?? (clip.hook_title || social("clipFallback", { order: clip.clip_order })).slice(0, 100);
  const plan = chosen.map((clip, index) => ({ clip, slot: dailySlot(start, index), title: title(clip).trim() }));

  const suggested = useRef(false);
  const canSuggest = exported && !!selected && eligible.length > 0;
  useEffect(() => {
    if (canSuggest && !suggested.current) {
      suggested.current = true;
      toast(t("planRest"), { action: { label: t("plan"), onClick: () => setOpen(true) } });
    }
  }, [canSuggest, t]);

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
      toast.success(t("scheduled", { n: count }));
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

  if (!open && (!eligible.length || !providers.some(p => p.configured && p.provider !== "tiktok"))) return null;
  return <>
    <Button size="sm" variant={exported ? "default" : "outline"} onClick={() => setOpen(true)}>
      <CalendarDays />{t(exported ? "planRest" : "plan")}
    </Button>
    <Dialog open={open} onOpenChange={value => { if (!busy) setOpen(value); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto" data-ph-no-capture>
        <DialogHeader>
          <DialogTitle>{t("plan")}</DialogTitle>
          <DialogDescription>{t("daily")}</DialogDescription>
        </DialogHeader>
        {uncertain ? <p role="alert">{t("uncertain")} <Link className="underline" href="/calendar">{t("calendar")}</Link></p> :
          !selected ? <Link className="underline" href="/settings/social">{t("connect")}</Link> :
          <fieldset disabled={busy} className="min-w-0 space-y-4 text-sm">
            <div className="grid gap-2 sm:grid-cols-2">
              <select className="h-10 min-w-0 rounded-md border bg-background px-2" aria-label={t("account")} value={selected.id}
                onChange={e => { setAccount(e.target.value); setPrivacy(""); setOmit([]); setSubmitted([]); }}>
                {available.map(a => <option key={a.id} value={a.id}>{a.provider} · {a.display_name || a.username}</option>)}
              </select>
              <select className="h-10 rounded-md border bg-background px-2" aria-label={t("visibility")} value={privacy} onChange={e => setPrivacy(e.target.value)}>
                <option value="">{t("visibility")}</option>
                {levels.map(level => <option key={level} value={level}>{social(`privacy.${level}`)}</option>)}
              </select>
            </div>
            <label className="block">{t("start")} · {Intl.DateTimeFormat().resolvedOptions().timeZone}
              <Input className="mt-1" type="datetime-local" value={start} onChange={e => setStart(e.target.value)} />
            </label>
            <div className="divide-y border-y">
              {eligible.map(clip => {
                const line = plan.find(item => item.clip === clip);
                return <div key={clip.id} className="flex items-center gap-3 py-2">
                  <input type="checkbox" aria-label={title(clip)} checked={!!line} onChange={() => setOmit(prev => line ? [...prev, clip.id] : prev.filter(id => id !== clip.id))} />
                  <div className="min-w-0 flex-1">
                    <span className="block text-xs text-muted-foreground">{line?.slot?.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) ?? "—"}</span>
                    <input className="w-full bg-transparent py-1 font-medium" maxLength={100} aria-label={social("title")} value={title(clip)}
                      onChange={e => setTitles({ ...titles, [clip.id]: e.target.value })} />
                  </div>
                </div>;
              })}
            </div>
            <Button className="w-full" disabled={!visibility || !chosen.length || busy} onClick={() => void schedule()}>{t("confirm", { n: chosen.length })}</Button>
          </fieldset>}
      </DialogContent>
    </Dialog>
  </>;
}
