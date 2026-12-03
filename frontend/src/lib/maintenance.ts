/** A planned maintenance window as the app and /status read it. Times are ISO strings. */
export type MaintenanceWindow = {
  id: string;
  title: string;
  description: string;
  startsAt: string;
  endsAt: string;
};

export type ManagedMaintenanceWindow = MaintenanceWindow & { isPublished: boolean; hostedOnly: boolean };

/** The in-app banner appears this long before a window starts. */
export const MAINTENANCE_NOTICE_MS = 48 * 60 * 60 * 1000;

export const MAINTENANCE_UPDATED_EVENT = "supoclip:maintenance-updated";

/** Windows are planned and announced in Zurich time, like the rest of /status. */
export const MAINTENANCE_TIME_ZONE = "Europe/Zurich";

export type MaintenancePhase = "later" | "upcoming" | "active" | "over";

export function maintenancePhase(window: Pick<MaintenanceWindow, "startsAt" | "endsAt">, now = Date.now()): MaintenancePhase {
  const start = new Date(window.startsAt).getTime();
  const end = new Date(window.endsAt).getTime();
  if (now >= end) return "over";
  if (now >= start) return "active";
  if (start - now <= MAINTENANCE_NOTICE_MS) return "upcoming";
  return "later";
}

/** The window the banner shows: one in progress first, then the soonest within the notice period. */
export function bannerWindow<T extends MaintenanceWindow>(windows: T[], now = Date.now()): T | null {
  const sorted = [...windows].sort((a, b) => new Date(a.startsAt).getTime() - new Date(b.startsAt).getTime());
  return sorted.find((window) => maintenancePhase(window, now) === "active")
    ?? sorted.find((window) => maintenancePhase(window, now) === "upcoming")
    ?? null;
}

/** "Sunday, 6 December, 16:00–17:00" in the reader's language, Zurich time. A window across midnight names both days. */
export function formatMaintenanceRange(window: Pick<MaintenanceWindow, "startsAt" | "endsAt">, locale: string): string {
  const start = new Date(window.startsAt);
  const end = new Date(window.endsAt);
  const day = new Intl.DateTimeFormat(locale, { timeZone: MAINTENANCE_TIME_ZONE, weekday: "long", day: "numeric", month: "long" });
  const time = new Intl.DateTimeFormat(locale, { timeZone: MAINTENANCE_TIME_ZONE, hour: "numeric", minute: "2-digit" });
  if (day.format(start) === day.format(end)) return `${day.format(start)}, ${time.format(start)}–${time.format(end)}`;
  return `${day.format(start)}, ${time.format(start)} – ${day.format(end)}, ${time.format(end)}`;
}

export function formatMaintenanceTime(iso: string, locale: string): string {
  return new Intl.DateTimeFormat(locale, { timeZone: MAINTENANCE_TIME_ZONE, hour: "numeric", minute: "2-digit" }).format(new Date(iso));
}
