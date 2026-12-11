import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useTaskProgress } from "./use-task-progress";

class FakeEventSource extends EventTarget {
  static instances: FakeEventSource[] = [];
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  close = vi.fn();
  constructor(public url: string) { super(); FakeEventSource.instances.push(this); }
  emit(type: string, data: unknown) { this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data) })); }
}

describe("generation progress recovery", () => {
  beforeEach(() => { vi.useFakeTimers(); FakeEventSource.instances = []; vi.stubGlobal("EventSource", FakeEventSource); });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("keeps reconnecting after a disconnect and reconciles missed completion", async () => {
    const refresh = vi.fn().mockResolvedValue(true);
    const onClip = vi.fn();
    const onProgress = vi.fn();
    const { result, rerender, unmount } = renderHook(({ active }) => useTaskProgress({ taskId: "one", active, refresh, onClip, onProgress }), { initialProps: { active: true } });
    const source = FakeEventSource.instances[0];
    await act(async () => { source.onerror?.(); });
    expect(source.close).not.toHaveBeenCalled();
    expect(result.current.reconnecting).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(refresh).toHaveBeenCalledTimes(2);
    await act(async () => { source.onopen?.(); source.emit("clip_ready", { clip: { id: "clip" } }); });
    expect(refresh).toHaveBeenCalledTimes(3);
    expect(onClip).toHaveBeenCalledWith({ id: "clip" });
    expect(result.current.reconnecting).toBe(false);
    await act(async () => { source.emit("progress", { status: "completed", progress: 100 }); });
    expect(refresh).toHaveBeenCalledTimes(4);
    rerender({ active: false });
    expect(source.close).toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(refresh).toHaveBeenCalledTimes(4);
    unmount();
  });

  it("queues a fresh snapshot if the reconnect races the disconnect read", async () => {
    let finish!: () => void;
    const refresh = vi.fn().mockResolvedValue(true)
      .mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }));
    const { unmount } = renderHook(() =>
      useTaskProgress({ taskId: "one", active: true, refresh, onProgress: vi.fn(), onClip: vi.fn() }),
    );
    const source = FakeEventSource.instances[0];
    act(() => { source.onerror?.(); source.onopen?.(); });
    expect(refresh).toHaveBeenCalledTimes(1);
    await act(async () => finish());
    expect(refresh).toHaveBeenCalledTimes(2);
    unmount();
  });

  it("recovers malformed events and never overlaps background requests", async () => {
    let resolve!: () => void;
    const refresh = vi.fn(() => new Promise<void>((done) => { resolve = done; }));
    const { unmount } = renderHook(() => useTaskProgress({ taskId: "one", active: true, refresh, onProgress: vi.fn(), onClip: vi.fn() }));
    const source = FakeEventSource.instances[0];
    act(() => source.dispatchEvent(new MessageEvent("progress", { data: "broken" })));
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(refresh).toHaveBeenCalledTimes(1);
    await act(async () => resolve());
    unmount();
    expect(source.close).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("stops 5s polling while SSE is open and active, and runs a 30s idle safety reconcile", async () => {
    const refresh = vi.fn().mockResolvedValue(true);
    const onProgress = vi.fn();
    const { unmount } = renderHook(() =>
      useTaskProgress({ taskId: "one", active: true, refresh, onProgress, onClip: vi.fn() }),
    );
    const source = FakeEventSource.instances[0];

    act(() => { source.onopen?.(); });
    // Active SSE progress ticks every 5s should trigger zero redundant HTTP reconciles.
    for (let tick = 1; tick <= 4; tick += 1) {
      await act(async () => {
        source.emit("progress", { status: "processing", progress: tick * 20 });
        await vi.advanceTimersByTimeAsync(5000);
      });
    }
    expect(onProgress).toHaveBeenCalledTimes(4);
    expect(refresh).not.toHaveBeenCalled();

    // After 30s of complete SSE silence, a single safety-net reconcile runs.
    await act(async () => { await vi.advanceTimersByTimeAsync(25_000); });
    expect(refresh).toHaveBeenCalledTimes(1);
    unmount();
  });

  it("pauses periodic polling while the tab is hidden and reconciles when visible again", async () => {
    const refresh = vi.fn().mockResolvedValue(true);
    const originalVisibility = Object.getOwnPropertyDescriptor(document, "visibilityState");
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    try {
      const { unmount } = renderHook(() =>
        useTaskProgress({ taskId: "one", active: true, refresh, onProgress: vi.fn(), onClip: vi.fn() }),
      );
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(refresh).not.toHaveBeenCalled();

      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      expect(refresh).toHaveBeenCalledTimes(1);
      unmount();
    } finally {
      if (originalVisibility) Object.defineProperty(document, "visibilityState", originalVisibility);
      else Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    }
  });
});
