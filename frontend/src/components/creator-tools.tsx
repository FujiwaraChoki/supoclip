"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, ChartNoAxesCombined, Clapperboard, Radio, WandSparkles } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { toast } from "sonner";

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
  prefs?: { channel?: string; automatic: boolean; budget: number; clip_limit: number; spent: number; reminders: boolean; feed_error: boolean };
};

function styleLink(id: string) {
  return `/?mode=manual&style=${encodeURIComponent(id)}`;
}

export function CreatorTools({ taskId, children }: { taskId?: string; children?: ReactNode }) {
  const { data: session } = useSession();
  const uid = session?.user?.id;
  const t = useTranslations("common.creator");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const { data, refetch } = useQuery({
    queryKey: ["creator-home", uid], enabled: !!uid,
    queryFn: () => creatorRequest<Workspace>("home"), retry: false,
  });
  const variant = data?.variant;
  useEffect(() => {
    if (variant) trackEvent("creator_tools_shown", { variant, surface: taskId ? "project" : "home" });
  }, [variant, taskId, uid]);
  if (!data || !Array.isArray(data.uploads) || variant === "control") return null;
  const { latest, preferred, top, uploads, prefs } = data;
  if (!latest && !taskId && !prefs?.channel && !prefs?.reminders) return null;

  async function change(path: string, body: object) {
    if (busy) return;
    setBusy(true);
    try {
      const result = await creatorRequest<{ task_id?: string }>(path, body);
      if (result.task_id) {
        window.location.assign(`/tasks/${result.task_id}`);
        return;
      }
      await refetch();
      toast.success(t("saved"));
    } catch (error) {
      const status = error instanceof Error ? error.message : "";
      toast.error(t(status === "422" && path === "channel" ? "invalid" : status === "409" || status === "402" ? "limit" : "failed"));
    } finally {
      setBusy(false);
    }
  }
  const manage = (
    <Button type="button" size="sm" variant="outline" onClick={() => setOpen(true)}>
      <Radio />{prefs?.channel ? t("manage") : t("watch")}
      {uploads.length > 0 && <span className="rounded-full bg-primary px-1.5 text-xs text-primary-foreground">{uploads.length}</span>}
    </Button>
  );
  const style = taskId ?? preferred ?? latest?.id;
  const reuse = style && <Button asChild variant="ghost" size="sm"><a href={styleLink(style)}><WandSparkles />{t(!taskId && preferred ? "favorite" : "reuse")}</a></Button>;

  return <>
    {taskId ? <div className="mb-5 flex flex-wrap items-center gap-2">{children}{reuse}{manage}</div> :
      <section className="mt-8 rounded-2xl border bg-card p-4 text-left shadow-sm sm:px-5" aria-label={t("resume")}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          {latest && <Link href={`/tasks/${latest.id}`} className="group flex min-w-0 flex-1 basis-48 items-center gap-3">
            <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-muted"><Clapperboard className="size-5" /></span>
            <div className="min-w-0">
              <p className="text-xs text-muted-foreground">{t("resume")} · {t("clips", { n: latest.clips })}</p>
              <p className="truncate text-sm font-semibold group-hover:underline">{latest.title}</p>
            </div>
          </Link>}
          <div className="flex flex-wrap items-center gap-1">{reuse}{manage}</div>
        </div>
        {top && <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-t pt-3 text-xs">
          <Link href="/analytics" className="flex items-center gap-2 font-semibold hover:underline"><ChartNoAxesCombined className="size-4 text-orange-600" />{t("views", { n: Number(top.total) })}</Link>
          <span className="min-w-0 flex-1 basis-40 truncate text-muted-foreground" title={top.title}>{t("best", { n: Number(top.views) })} · {top.title}</span>
          <a className="inline-flex items-center gap-1 font-medium hover:underline" href={styleLink(top.task_id)}>{t("more")} <ArrowUpRight className="size-3.5" /></a>
          {top.hook_type && <p className="w-full text-muted-foreground">{t("hook", { hook: top.hook_type.replaceAll("_", " ") })}</p>}
        </div>}
        {(data.can_mail || prefs?.reminders) && <label className="mt-3 flex cursor-pointer items-center gap-2 border-t pt-3 text-xs text-muted-foreground">
          <input type="checkbox" disabled={busy} checked={!!prefs?.reminders} onChange={e => void change("action", { action: e.target.checked ? "enable" : "disable" })} />
          {t("emails")}
        </label>}
      </section>}
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto" data-ph-no-capture>
        <DialogHeader><DialogTitle>{t("watch")}</DialogTitle><DialogDescription>{t("intro")}</DialogDescription></DialogHeader>
        {prefs?.channel ? <>
          <div className="rounded-xl border bg-muted/40 p-4 text-sm">
            <a className="break-all font-medium underline" href={`https://www.youtube.com/channel/${prefs.channel}`} target="_blank" rel="noreferrer">{prefs.channel}</a>
            <p className="mt-2">{t(prefs.automatic ? "auto" : "review")} · {t("max", { n: prefs.clip_limit })}</p>
            <p>{t("spent", { n: prefs.spent, total: prefs.budget })}</p>
            {prefs.feed_error && <p role="alert">{t("feedError")}</p>}
          </div>
          {uploads.length === 0 && <p className="text-sm text-muted-foreground">{t("empty")}</p>}
          {uploads.map(item => <div key={item.id} className="space-y-2 border-t pt-3">
            <a className="block text-sm font-medium hover:underline" href={`https://www.youtube.com/watch?v=${item.video}`} target="_blank" rel="noreferrer">{item.title} ↗</a>
            <Button size="sm" disabled={busy} onClick={() => void change("action", { action: "approve", id: item.id })}>{t("approve")}</Button>
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => void change("action", { action: "skip", id: item.id })}>{t("skip")}</Button>
          </div>)}
          <Button variant="outline" disabled={busy} onClick={() => void change("action", { action: "stop" })}>{t("stop")}</Button>
        </> : <form className="space-y-4 text-sm" onSubmit={event => {
          event.preventDefault();
          const values = new FormData(event.currentTarget);
          void change("channel", { channel: values.get("channel"), clips: Number(values.get("clips")), budget: Number(values.get("budget")), automatic: values.has("auto"), style: values.has("style") ? style : null });
        }}>
          <label className="block">{t("channel")}<Input className="mt-1.5" name="channel" required maxLength={180} placeholder="youtube.com/@…" /></label>
          <div className="grid grid-cols-2 gap-3">
            <label>{t("cap")}<Input name="clips" type="number" required min={1} max={10} defaultValue={3} className="mt-1.5" /></label>
            <label>{t("budget")}<Input name="budget" type="number" min={1} max={10000} required defaultValue={60} className="mt-1.5" /></label>
          </div>
          {style && <label className="flex items-center gap-2"><input type="checkbox" name="style" defaultChecked />{t(taskId || !preferred ? "reuse" : "favorite")}</label>}
          <label className="flex items-start gap-2 rounded-xl border p-3"><input type="checkbox" name="auto" className="mt-1" />
            <span>{t("auto")}<span className="mt-1 block text-xs text-muted-foreground">{t("consent")}</span></span>
          </label>
          <Button className="w-full" disabled={busy}>{t("watch")}</Button>
        </form>}
      </DialogContent>
    </Dialog>
  </>;
}
