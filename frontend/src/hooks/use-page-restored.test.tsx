import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { usePageRestored } from "./use-page-restored";

describe("usePageRestored", () => {
  it("runs when Back restores the page from the browser's cache, not on a normal load", () => {
    const restored = vi.fn();
    const { unmount } = renderHook(() => usePageRestored(restored));
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: false }));
    expect(restored).not.toHaveBeenCalled();
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    expect(restored).toHaveBeenCalledOnce();
    unmount();
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    expect(restored).toHaveBeenCalledOnce();
  });
});
