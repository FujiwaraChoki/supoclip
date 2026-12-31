import { assignLanding, landingCookie, parseLandingSplit } from "./landing-experiment";

const SPLIT = "control:60, combined:40";

it("reads the split, and runs no test when it is empty or malformed", () => {
  expect(parseLandingSplit(SPLIT)).toEqual([["control", 60], ["combined", 40]]);
  for (const value of [undefined, "", "on", "combined", "combined:", "combined:x", "combined:-1", "other:50,combined:50", "combined:50,combined:50", "combined:1:2"]) expect(parseLandingSplit(value)).toEqual([]);
});

it("shows today's page, uncounted, while no test runs", () => {
  expect(assignLanding({ split: "", cookie: "combined" })).toEqual({ variant: "control", counted: false });
});

it("draws new visitors by weight", () => {
  const counts = { control: 0, combined: 0, footage: 0 };
  for (let i = 0; i < 1000; i += 1) counts[assignLanding({ split: SPLIT, random: () => i / 1000 }).variant] += 1;
  expect(counts).toEqual({ control: 600, combined: 400, footage: 0 });
});

it("keeps a returning visitor's version, unless it left the test", () => {
  expect(assignLanding({ split: SPLIT, cookie: "combined", random: () => 0 })).toEqual({ variant: "combined", counted: true });
  expect(assignLanding({ split: "control:50,combined:0", cookie: "combined", random: () => 0.9 })).toEqual({ variant: "control", counted: true });
  expect(assignLanding({ split: "combined:50,footage:50", cookie: "control", random: () => 0.9 })).toEqual({ variant: "footage", counted: true });
  expect(assignLanding({ split: SPLIT, cookie: "nonsense", random: () => 0 }).variant).toBe("control");
});

it("previews a version without counting it", () => {
  expect(assignLanding({ split: SPLIT, cookie: "control", preview: "combined" })).toEqual({ variant: "combined", counted: false });
  expect(assignLanding({ split: SPLIT, cookie: "control", preview: "nope" })).toEqual({ variant: "control", counted: true });
  expect(landingCookie("combined")).toBe("supoclip_landing_2=combined; path=/; max-age=7776000; samesite=lax");
});
