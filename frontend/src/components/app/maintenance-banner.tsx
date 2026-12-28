"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { WrenchIcon } from "@/components/icons";
import { intlLocale } from "@/i18n/config";
import { useInvalidateOnWindowEvent } from "@/lib/queries/window-events";
import {
  bannerWindow, formatMaintenanceRange, formatMaintenanceTime, maintenancePhase,
  MAINTENANCE_UPDATED_EVENT, type MaintenanceWindow,
} from "@/lib/maintenance";

const maintenanceKey = ["maintenance"] as const;

/** A 5xx or a dropped connection throws, so the query keeps the last list and retries later. */
async function loadMaintenance(): Promise<MaintenanceWindow[]> {
  const response = await fetch("/api/maintenance", { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to fetch maintenance windows: ${response.status}`);
  const data = (await response.json()) as { windows?: MaintenanceWindow[] };
  if (!Array.isArray(data.windows)) throw new Error("Malformed maintenance response");
  return data.windows;
}

/** Re-renders every 30 seconds so the banner turns from "scheduled" to "in progress" to gone on time. */
function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(interval);
  }, []);
  return now;
}

/** Planned downtime, from 48 hours before a window until it ends, on every signed-in page. */
export function MaintenanceBanner() {
  const t = useTranslations("status");
  const locale = intlLocale(useLocale());
  const now = useNow();
  const { data } = useQuery({ queryKey: maintenanceKey, queryFn: loadMaintenance, refetchInterval: 60_000, retry: false });
  useInvalidateOnWindowEvent("focus", maintenanceKey);
  useInvalidateOnWindowEvent(MAINTENANCE_UPDATED_EVENT, maintenanceKey);

  const window = bannerWindow(data ?? [], now);
  if (!window) return null;
  const active = maintenancePhase(window, now) === "active";

  return (
    <section
      role="status"
      aria-label={t("maintenance.bannerLabel")}
      className="border-b border-blue-200 bg-blue-50/80 px-4 py-3 text-blue-950 sm:px-6 dark:border-blue-900/60 dark:bg-blue-950/40 dark:text-blue-100"
    >
      <div className="mx-auto flex max-w-5xl items-start gap-3">
        <WrenchIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-blue-700 dark:text-blue-400" />
        <div className="min-w-0 flex-1 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
            <p className="font-semibold">
              {active
                ? t("maintenance.activeUntil", { time: formatMaintenanceTime(window.endsAt, locale) })
                : t("maintenance.scheduledFor", { range: formatMaintenanceRange(window, locale) })}
            </p>
            <Link href="/status" className="text-xs font-semibold underline underline-offset-2 hover:opacity-70">{t("maintenance.viewStatus")}</Link>
          </div>
          <p className="mt-1 leading-6 opacity-85">{window.description}</p>
        </div>
      </div>
    </section>
  );
}
