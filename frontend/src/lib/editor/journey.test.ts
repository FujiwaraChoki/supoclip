import { beforeEach, expect, it, vi } from "vitest";
import { trackEvent } from "@/lib/analytics";
import { draft } from "./document.test-fixture";
import { createEditorJourney } from "./journey";
import { limitEditorEvent } from "./event-privacy";

vi.mock("@/lib/analytics", () => ({ trackEvent: vi.fn() }));
beforeEach(() => vi.clearAllMocks());

it("records only the first ready state and meaningful change per visit", () => {
  const journey = createEditorJourney();
  const edited = { ...draft, words: [{ ...draft.words[0], text: "private" }] };
  journey.opened("first", 3);
  journey.ready(false);
  journey.opened("first", 2);
  journey.ready(true);
  journey.change(draft, edited, false);
  journey.change(edited, draft, true);
  journey.opened("second", 1);
  journey.ready(true);
  journey.change(edited, draft, true);

  expect(vi.mocked(trackEvent).mock.calls).toEqual([
    ["editor_opened", { clip_count: 3 }],
    ["editor_ready", { wait_ms: expect.any(Number), has_draft: false }],
    ["editor_first_change", { action: "words", elapsed_ms: expect.any(Number) }],
    ["editor_opened", { clip_count: 1 }],
    ["editor_ready", { wait_ms: expect.any(Number), has_draft: true }],
    ["editor_first_change", { action: "history", elapsed_ms: expect.any(Number) }],
  ]);
});

it("removes SDK URL and profile fields from editing and sharing events", () => {
  const event = {
    event: "clip_shared",
    uuid: "event",
    $set: { $current_url: "private" },
    $set_once: { $initial_referrer: "private" },
    properties: {
      $pathname: "private", $current_url: "private", $set: { $entry_url: "private" }, text: "private",
      token: "project", distinct_id: "account", scope: "selection", clip_count: 2,
    },
  };
  expect(limitEditorEvent(event)).toEqual({
    uuid: "event", event: "clip_shared",
    properties: { token: "project", distinct_id: "account", scope: "selection", clip_count: 2 },
  });
  expect(limitEditorEvent({ ...event, event: "$identify" }).properties).toBe(event.properties);
});
