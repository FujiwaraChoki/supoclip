"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { intlLocale } from "@/i18n/config";
import {
  formatMaintenanceRange, maintenancePhase, MAINTENANCE_UPDATED_EVENT, type ManagedMaintenanceWindow,
} from "@/lib/maintenance";

type Editor = Omit<ManagedMaintenanceWindow, "id">;

const NO_WINDOWS: ManagedMaintenanceWindow[] = [];
export const managedMaintenanceKey = ["admin", "maintenance"] as const;

const latestFirst = (a: ManagedMaintenanceWindow, b: ManagedMaintenanceWindow) =>
  new Date(b.startsAt).getTime() - new Date(a.startsAt).getTime();

/** ISO → the value a datetime-local input shows, in the admin's own time zone. */
function localDate(iso: string) {
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function emptyEditor(): Editor {
  const start = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000);
  start.setMinutes(0, 0, 0);
  const end = new Date(start.getTime() + 60 * 60 * 1000);
  return { title: "", description: "", startsAt: localDate(start.toISOString()), endsAt: localDate(end.toISOString()), isPublished: false, hostedOnly: false };
}

export function MaintenanceManager() {
  const t = useTranslations("admin");
  const locale = intlLocale(useLocale());
  const queryClient = useQueryClient();
  const [saveError, setSaveError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const list = useQuery({
    queryKey: managedMaintenanceKey,
    queryFn: async () => {
      const response = await fetch("/api/admin/maintenance", { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || t("maintenance.loadFailed"));
      return data.windows as ManagedMaintenanceWindow[];
    },
  });
  const items = list.data ?? NO_WINDOWS;
  const loading = !list.data && (list.isPending || list.isFetching);
  const loadError = list.isError && !list.isFetching ? list.error.message || t("maintenance.loadFailed") : null;
  const error = saveError ?? loadError;

  const changed = () => window.dispatchEvent(new Event(MAINTENANCE_UPDATED_EVENT));

  const saveMutation = useMutation({
    mutationFn: async ({ data, id }: { data: Editor; id: string | null }) => {
      const response = await fetch(id ? `/api/admin/maintenance/${encodeURIComponent(id)}` : "/api/admin/maintenance", {
        method: id ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || t("maintenance.saveFailed"));
      return id ? { ...data, id } : (result.window as ManagedMaintenanceWindow);
    },
    onMutate: () => { setSaveError(null); setMessage(null); },
    onSuccess: (saved) => {
      queryClient.setQueryData<ManagedMaintenanceWindow[]>(managedMaintenanceKey, (current = NO_WINDOWS) =>
        [saved, ...current.filter((item) => item.id !== saved.id)].sort(latestFirst));
      setEditor(null);
      setEditingId(null);
      setMessage(saved.isPublished ? t("maintenance.published") : t("maintenance.draftSaved"));
      changed();
    },
    onError: (err) => setSaveError(err instanceof Error ? err.message : t("maintenance.saveFailed")),
  });

  const deleteMutation = useMutation({
    mutationFn: async (id: string) => {
      const response = await fetch(`/api/admin/maintenance/${encodeURIComponent(id)}`, { method: "DELETE" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || t("maintenance.deleteFailed"));
      return id;
    },
    onMutate: () => { setSaveError(null); setMessage(null); },
    onSuccess: (id) => {
      queryClient.setQueryData<ManagedMaintenanceWindow[]>(managedMaintenanceKey, (current = NO_WINDOWS) => current.filter((item) => item.id !== id));
      setConfirmDelete(null);
      setMessage(t("maintenance.deleted"));
      changed();
    },
    onError: (err) => setSaveError(err instanceof Error ? err.message : t("maintenance.deleteFailed")),
  });

  const busy = saveMutation.isPending || deleteMutation.isPending;
  const save = (data: Editor, id: string | null) => saveMutation.mutate({ data, id });

  const badge = (item: ManagedMaintenanceWindow) => {
    if (!item.isPublished) return t("maintenance.draft");
    const phase = maintenancePhase(item);
    if (phase === "over") return t("maintenance.over");
    if (phase === "active") return t("maintenance.inProgress");
    return t("maintenance.scheduledBadge");
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">{t("maintenance.intro")}</p>
        <Button disabled={busy || loading} onClick={() => { setEditingId(null); setEditor(emptyEditor()); setMessage(null); }}>{t("maintenance.new")}</Button>
      </div>
      {error && <div role="alert" className="flex items-center gap-3 text-sm text-red-600">{error}{!editor && <Button variant="outline" size="sm" onClick={() => { setSaveError(null); void list.refetch(); }}>{t("maintenance.retry")}</Button>}</div>}
      {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
      {editor && (
        <form className="space-y-4 rounded-2xl border bg-background p-5" onSubmit={(event) => {
          event.preventDefault();
          save({ ...editor, startsAt: new Date(editor.startsAt).toISOString(), endsAt: new Date(editor.endsAt).toISOString() }, editingId);
        }}>
          <h2 className="font-semibold">{editingId ? t("maintenance.edit") : t("maintenance.new")}</h2>
          <label className="block space-y-1.5 text-sm font-medium">{t("maintenance.titleLabel")}<Input required maxLength={120} value={editor.title} onChange={(event) => setEditor({ ...editor, title: event.target.value })} disabled={busy} /></label>
          <label className="block space-y-1.5 text-sm font-medium">{t("maintenance.descriptionLabel")}<Textarea required maxLength={2000} value={editor.description} onChange={(event) => setEditor({ ...editor, description: event.target.value })} disabled={busy} /></label>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block space-y-1.5 text-sm font-medium">{t("maintenance.startsAt")}<Input type="datetime-local" required value={editor.startsAt} onChange={(event) => setEditor({ ...editor, startsAt: event.target.value })} disabled={busy} /></label>
            <label className="block space-y-1.5 text-sm font-medium">{t("maintenance.endsAt")}<Input type="datetime-local" required value={editor.endsAt} onChange={(event) => setEditor({ ...editor, endsAt: event.target.value })} disabled={busy} /></label>
          </div>
          <p className="text-xs text-muted-foreground">{t("maintenance.timeHint")}</p>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={editor.isPublished} onChange={(event) => setEditor({ ...editor, isPublished: event.target.checked })} disabled={busy} />{t("maintenance.publishOnSite")}</label>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={editor.hostedOnly} onChange={(event) => setEditor({ ...editor, hostedOnly: event.target.checked })} disabled={busy} />{t("maintenance.hostedOnly")}</label>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy}>{saveMutation.isPending ? t("maintenance.saving") : editor.isPublished ? t("maintenance.saveAndPublish") : t("maintenance.saveDraft")}</Button>
            <Button type="button" variant="outline" disabled={busy} onClick={() => { setEditor(null); setEditingId(null); }}>{t("cancel")}</Button>
          </div>
        </form>
      )}
      {loading ? <p className="text-sm text-muted-foreground">{t("maintenance.loadingList")}</p> : !items.length ? <p className="rounded-2xl border p-8 text-center text-sm text-muted-foreground">{t("maintenance.empty")}</p> : (
        <div className="divide-y overflow-hidden rounded-2xl border bg-background">
          {items.map((item) => (
            <article key={item.id} className="space-y-3 p-5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="font-semibold">{item.title}</h2>
                <Badge variant={item.isPublished ? "default" : "outline"}>{badge(item)}</Badge>
                {item.hostedOnly && <Badge variant="outline">{t("maintenance.hostedOnlyBadge")}</Badge>}
              </div>
              <p className="text-xs text-muted-foreground">{formatMaintenanceRange(item, locale)} {t("maintenance.zurich")}</p>
              <p className="whitespace-pre-wrap text-sm text-muted-foreground">{item.description}</p>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" size="sm" disabled={busy} onClick={() => { setEditingId(item.id); setEditor({ ...item, startsAt: localDate(item.startsAt), endsAt: localDate(item.endsAt) }); setMessage(null); }}>{t("maintenance.editAction")}</Button>
                <Button variant="outline" size="sm" disabled={busy} onClick={() => save({ ...item, isPublished: !item.isPublished }, item.id)}>{item.isPublished ? t("maintenance.hide") : t("maintenance.publish")}</Button>
                {confirmDelete === item.id
                  ? <Button variant="destructive" size="sm" disabled={busy} onClick={() => deleteMutation.mutate(item.id)}>{t("maintenance.confirmDelete")}</Button>
                  : <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirmDelete(item.id)}>{t("maintenance.delete")}</Button>}
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
