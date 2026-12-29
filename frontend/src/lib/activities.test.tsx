import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { type Activity, activitySource, shownOn, useActivities } from "./activities";

const activity = (changes: Partial<Activity> = {}): Activity =>
  ({ id: "export", title: "Exporting", detail: "2 of 4", progress: 0.5, state: "running", href: "/list", ...changes });
const sources: { stop(): void }[] = [];
const source = () => { const made = activitySource(); sources.push(made); return made; };
afterEach(() => act(() => sources.splice(0).forEach((made) => made.stop())));
/** The titles on screen after `change`. */
const titles = (change: () => void) => {
  const { result } = renderHook(useActivities);
  act(change);
  return result.current.map(({ title }) => title);
};

it("updates an activity in place and takes away what its source put there", () => {
  const [exports, uploads] = [source(), source()];
  expect(titles(() => {
    exports.put(activity());
    uploads.put(activity({ id: "upload", title: "Uploading" }));
    exports.put(activity({ title: "Almost exported" }));
  })).toEqual(["Almost exported", "Uploading"]);
  expect(titles(() => { exports.remove("upload"); exports.stop(); })).toEqual(["Uploading"]);
});

it("lets a new page take over before the old one is gone", () => {
  const [old, next] = [source(), source()];
  expect(titles(() => {
    old.put(activity());
    next.put(activity({ title: "Exporting still" }));
    old.stop();
  })).toEqual(["Exporting still"]);
});

it("only shows how far it is on its own page, and nothing that page says anyway", () => {
  expect(shownOn(activity(), "/calendar")).toBe("card");
  expect(shownOn(activity(), "/list")).toBe("progress");
  expect(shownOn(activity({ progress: null }), "/list")).toBeNull();
  expect(shownOn(activity({ state: "ready", progress: 1 }), "/list")).toBeNull();
});
