import { describe, expect, it, vi } from "vitest";
import { releaseFinishedSubscriptionSchedule, releaseSubscriptionSchedule } from "./stripe-subscription-schedule";

const NOW = new Date("2026-12-23T00:00:00Z");
const seconds = (iso: string) => Date.parse(iso) / 1000;

function client(schedule: Record<string, unknown> = {}) {
  const release = vi.fn(async () => ({}));
  const retrieve = vi.fn(async () => ({
    status: "active", end_behavior: "release", phases: [{ start_date: seconds("2026-12-01T00:00:00Z") }], ...schedule,
  }));
  return { stripe: { subscriptionSchedules: { release, retrieve } } as never, release };
}

describe("subscription schedules", () => {
  it("does nothing without a schedule, so a retried cancellation passes", async () => {
    const { stripe, release } = client();
    await releaseSubscriptionSchedule(stripe, { schedule: null });
    await releaseFinishedSubscriptionSchedule(stripe, { schedule: null }, NOW);
    expect(release).not.toHaveBeenCalled();
  });

  it("releases a schedule that has nothing left to do before a plan change", async () => {
    const { stripe, release } = client();
    await releaseFinishedSubscriptionSchedule(stripe, { schedule: "sub_sched_example" }, NOW);
    expect(release).toHaveBeenCalledWith("sub_sched_example");
  });

  it.each([
    ["a later phase", { phases: [{ start_date: seconds("2027-01-01T00:00:00Z") }] }],
    ["an end that cancels", { end_behavior: "cancel" }],
    ["a finished status", { status: "completed" }],
  ])("keeps a schedule with %s: opening the portal is not a change yet", async (_name, schedule) => {
    const { stripe, release } = client(schedule);
    await releaseFinishedSubscriptionSchedule(stripe, { schedule: "sub_sched_example" }, NOW);
    expect(release).not.toHaveBeenCalled();
  });
});
