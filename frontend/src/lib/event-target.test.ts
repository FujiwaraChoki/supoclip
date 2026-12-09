import { afterEach, describe, expect, it } from "vitest";

import { closestFromEvent } from "./event-target";

function keydownOn(target: EventTarget): KeyboardEvent {
  let seen: KeyboardEvent | null = null;
  target.addEventListener("keydown", (event) => { seen = event as KeyboardEvent; }, { once: true });
  target.dispatchEvent(new KeyboardEvent("keydown", { key: "n" }));
  return seen!;
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("closestFromEvent", () => {
  it("matches from an element target", () => {
    document.body.innerHTML = `<div role="dialog"><input /></div>`;
    const event = keydownOn(document.querySelector("input")!);
    expect(closestFromEvent(event, "[role=dialog]")).toBe(document.querySelector("[role=dialog]"));
    expect(closestFromEvent(event, "textarea")).toBeNull();
  });

  it("matches a text node target from its parent element", () => {
    document.body.innerHTML = `<div contenteditable="true">text</div>`;
    const event = keydownOn(document.querySelector("div")!.firstChild!);
    expect(closestFromEvent(event, "[contenteditable=true]")).toBe(document.querySelector("div"));
  });

  it("matches nothing when the target is the window or the document", () => {
    expect(closestFromEvent(keydownOn(window), "input")).toBeNull();
    expect(closestFromEvent(keydownOn(document), "input")).toBeNull();
  });

  it("matches nothing for an event that was never dispatched", () => {
    expect(closestFromEvent(new KeyboardEvent("keydown"), "input")).toBeNull();
  });
});
