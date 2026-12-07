import { parseFalseEnabled } from "@/lib/monetization";
import { MAINTENANCE_NOTICE_MS } from "@/lib/maintenance";
import { getPrismaClient } from "@/server/prisma";

export { requireAnnouncementAdmin as requireMaintenanceAdmin } from "@/server/announcements";

const publicFields = { id: true, title: true, description: true, startsAt: true, endsAt: true } as const;

/** supoclip.com runs with NEXT_PUBLIC_SELF_HOST=false; anything else is a self-hosted install. */
function hosted() {
  return parseFalseEnabled(process.env.NEXT_PUBLIC_SELF_HOST);
}

/**
 * Published windows that have not ended, soonest first. `noticeOnly` keeps those that start
 * within the banner's notice period (the app); /status lists every upcoming window.
 * Hosted-only windows describe supoclip.com and stay hidden on self-hosted installs.
 */
export function findPublicMaintenanceWindows({ noticeOnly = false, now = new Date() }: { noticeOnly?: boolean; now?: Date } = {}) {
  return getPrismaClient().maintenanceWindow.findMany({
    where: {
      isPublished: true,
      endsAt: { gt: now },
      ...(noticeOnly ? { startsAt: { lte: new Date(now.getTime() + MAINTENANCE_NOTICE_MS) } } : {}),
      ...(hosted() ? {} : { hostedOnly: false }),
    },
    orderBy: [{ startsAt: "asc" }, { id: "asc" }],
    select: publicFields,
  });
}

export function parseMaintenanceWindow(body: unknown) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return { error: "Invalid maintenance window" } as const;
  const input = body as Record<string, unknown>;
  const limits = { title: 120, description: 2000 } as const;
  const text = {} as Record<keyof typeof limits, string>;
  for (const field of Object.keys(limits) as (keyof typeof limits)[]) {
    const value = input[field];
    if (typeof value !== "string" || !value.trim() || value.trim().length > limits[field]) {
      return { error: `${field} must be between 1 and ${limits[field]} characters` } as const;
    }
    text[field] = value.trim();
  }
  const startsAt = typeof input.startsAt === "string" ? new Date(input.startsAt) : new Date(NaN);
  const endsAt = typeof input.endsAt === "string" ? new Date(input.endsAt) : new Date(NaN);
  if (Number.isNaN(startsAt.getTime()) || Number.isNaN(endsAt.getTime())) {
    return { error: "Choose a valid start and end time" } as const;
  }
  if (endsAt.getTime() <= startsAt.getTime()) return { error: "The window must end after it starts" } as const;
  if (typeof input.isPublished !== "boolean") return { error: "Choose draft or published" } as const;
  const hostedOnly = input.hostedOnly === undefined ? false : input.hostedOnly;
  if (typeof hostedOnly !== "boolean") return { error: "Invalid hosted-only setting" } as const;
  return { data: { ...text, startsAt, endsAt, isPublished: input.isPublished, hostedOnly } } as const;
}
