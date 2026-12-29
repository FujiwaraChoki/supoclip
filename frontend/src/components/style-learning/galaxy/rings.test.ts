import { expect, it } from "vitest";

import { RINGS, ringOf, spreadOnRings } from "./rings";

const TURN = Math.PI * 2;

it("spreads the clips of a style evenly over its ring", () => {
  const angles = spreadOnRings(new Map([["a", 0], ["b", 1], ["c", 0], ["d", 0]]));
  expect([angles.get("a"), angles.get("c"), angles.get("d")]).toEqual([0, TURN / 3, (TURN * 2) / 3]);
  expect(angles.get("b")).toBe(0);
});

it("gives every one of six styles its own ring, and still has room if there were more", () => {
  expect(new Set([0, 1, 2, 3, 4, 5].map(ringOf)).size).toBe(6);
  expect(RINGS[ringOf(9)]).toBeDefined();
  const shared = spreadOnRings(new Map([["a", 0], ["b", 6]]));
  expect(shared.get("a")).not.toBe(shared.get("b"));
});

it("closes the gap when a clip turns out to belong to another style", () => {
  const groups = new Map([["a", 0], ["b", 0], ["c", 0]]);
  groups.set("b", 1);
  const angles = spreadOnRings(groups);
  expect(angles.get("c")! - angles.get("a")!).toBe(Math.PI);
});
