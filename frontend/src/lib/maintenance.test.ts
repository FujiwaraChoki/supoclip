import { bannerWindow, formatMaintenanceRange, maintenancePhase, type MaintenanceWindow } from "./maintenance";

const window = (id: string, startsAt: string, endsAt: string): MaintenanceWindow => ({
  id, title: "Server updates", description: "SupoClip will be briefly unavailable.", startsAt, endsAt,
});
const sunday = window("sunday", "2026-12-06T15:00:00Z", "2026-12-06T16:00:00Z");
const at = (iso: string) => new Date(iso).getTime();

it("is announced 48 hours ahead, active during the window, and gone once it ends", () => {
  expect(maintenancePhase(sunday, at("2026-12-04T14:59:00Z"))).toBe("later");
  expect(maintenancePhase(sunday, at("2026-12-04T15:00:00Z"))).toBe("upcoming");
  expect(maintenancePhase(sunday, at("2026-12-06T15:00:00Z"))).toBe("active");
  expect(maintenancePhase(sunday, at("2026-12-06T15:59:59Z"))).toBe("active");
  expect(maintenancePhase(sunday, at("2026-12-06T16:00:00Z"))).toBe("over");
});

it("shows the window in progress before a later upcoming one", () => {
  const later = window("later", "2026-12-07T10:00:00Z", "2026-12-07T11:00:00Z");
  expect(bannerWindow([later, sunday], at("2026-12-06T15:30:00Z"))?.id).toBe("sunday");
  expect(bannerWindow([later, sunday], at("2026-12-06T16:30:00Z"))?.id).toBe("later");
  expect(bannerWindow([later, sunday], at("2026-12-01T00:00:00Z"))).toBeNull();
});

it("formats the window in Zurich time in the reader's language", () => {
  expect(formatMaintenanceRange(sunday, "en-US")).toBe("Sunday, December 6, 4:00 PM–5:00 PM");
  expect(formatMaintenanceRange(sunday, "de-CH")).toBe("Sonntag, 6. Dezember, 16:00–17:00");
  expect(formatMaintenanceRange(sunday, "en-GB")).toBe("Sunday 6 December, 16:00–17:00");
  expect(formatMaintenanceRange(window("overnight", "2026-12-06T22:30:00Z", "2026-12-07T00:30:00Z"), "en-GB"))
    .toBe("Sunday 6 December, 23:30 – Monday 7 December, 1:30");
});
