import { describe, expect, it } from "vitest";
import { desktopPlan } from "./desktop-plan";

describe("desktop plan selection", () => {
  it("reads supported plans with an explicit billing interval", () => {
    expect(desktopPlan(new URLSearchParams("desktopPlan=scale&interval=year"))).toEqual({
      plan: "scale",
      interval: "year",
    });
    expect(desktopPlan(new URLSearchParams("desktopPlan=pro&interval=month"))).toEqual({
      plan: "pro",
      interval: "month",
    });
  });

  it.each(["", "desktopPlan=pro", "desktopPlan=team&interval=year", "desktopPlan=scale&interval=weekly"])(
    "ignores invalid or unrelated queries (%s)",
    (query) => expect(desktopPlan(new URLSearchParams(query))).toBeNull(),
  );
});
