"use client";

import { useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { CalendarIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatBillingPlanName } from "@/lib/billing-plans";

const subscribe = () => () => {};

type Target = {
  id: string;
  name: string;
  available: boolean;
  grant: { plan: string; start: string; end: string; scheduled: boolean } | null;
};

export function PlanGrant({ personal, teams }: { personal: Target; teams: Target[] }) {
  const t = useTranslations("admin.grant");
  const router = useRouter();
  const [workspace, setWorkspace] = useState("");
  const [plan, setPlan] = useState("pro");
  const [start, setStart] = useState("");
  const [days, setDays] = useState("14");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const target = teams.find((team) => team.id === workspace) ?? personal;
  const grant = target.grant;
  const teamId = target === personal ? null : target.id;
  const select = "mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm";
  const mounted = useSyncExternalStore(subscribe, () => true, () => false);
  const date = (value: string) => mounted
    ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "long" })
    : new Date(value).toUTCString();

  async function save() {
    if (busy || (grant && !window.confirm(t("confirm", { name: target.name })))) return;
    setBusy(true);
    setError(false);
    try {
      const response = await fetch(`/api/admin/users/${personal.id}/plan-grant`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(grant
          ? { action: "revoke", teamId, expectedEnd: grant.end }
          : { action: "grant", teamId, plan: teamId ? "team" : plan,
              start: start ? new Date(start).toISOString() : null, days: Number(days) }),
      });
      if (!response.ok) setError(true);
      router.refresh();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="space-y-3 border-b p-5 text-sm" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <h3 className="flex items-center gap-2 font-semibold"><CalendarIcon size={16} />{t("title")}</h3>
      <fieldset className="space-y-3" disabled={busy}>
        <div className="grid gap-3 sm:grid-cols-2">
          <label>{t("workspace")}
            <select className={select} value={workspace} onChange={(e) => { setWorkspace(e.target.value); setError(false); }}>
              <option value="">{t("personal")}</option>
              {teams.map((team) => <option key={team.id} value={team.id}>{team.name}</option>)}
            </select>
          </label>
          {grant ? (
            <div className="rounded-lg bg-muted px-3 py-2">
              <strong>{formatBillingPlanName(grant.plan)}</strong> · {!target.available ? t("suspended") : grant.scheduled ? t("scheduled") : t("active")}
            </div>
          ) : target.available && (
            <label>{t("plan")}
              <select className={select} value={teamId ? "team" : plan} disabled={!!teamId} onChange={(e) => setPlan(e.target.value)}>
                {teamId ? <option value="team">Team</option> : <><option value="pro">Pro</option><option value="scale">Creator</option></>}
              </select>
            </label>
          )}
        </div>
        {grant ? (
          <>
            <p>{date(grant.start)} – {date(grant.end)}</p>
            <Button type="submit" variant="outline" size="sm">{t("revoke")}</Button>
          </>
        ) : target.available ? (
          <>
            <div className="grid grid-cols-[minmax(0,1fr)_6rem] gap-3">
              <label className="min-w-0">{t("start")}
                <Input className="mt-1" type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} />
              </label>
              <label>{t("days")}
                <Input className="mt-1" type="number" min={1} max={365} required value={days} onChange={(e) => setDays(e.target.value)} />
              </label>
            </div>
            <p className="text-xs text-muted-foreground">{t("hint")}</p>
            <Button type="submit" size="sm">{start ? t("schedule") : t("now")}</Button>
          </>
        ) : <p className="text-muted-foreground">{t("unavailable")}</p>}
      </fieldset>
      {error && <p role="alert" className="text-destructive">{t("error")}</p>}
    </form>
  );
}
