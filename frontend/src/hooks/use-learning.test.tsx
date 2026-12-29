import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { clip, emit, FakeEventSource, runOf } from "@/test/fake-learning";
import { useLearning, useLiveLearning } from "./use-learning";

vi.mock("@/lib/auth-client", () => ({ useSession: () => ({ data: { user: { id: "user-1" } } }) }));

const note = (id: string) => ({ clip_id: id, text: `About ${id}.`, mood: "look", group: 0, learned: 1, total: 2 });
let answer: () => Promise<Response>;

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  const run = runOf([clip("a"), clip("b")]);
  answer = async () => Response.json({ enabled: true, run, after: "5-0" });
  vi.stubGlobal("fetch", vi.fn(() => answer()));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("opens one stream however many listen, and closes it with the last one", async () => {
  const [first, second] = [vi.fn(), vi.fn()];
  const { result, rerender, unmount } = renderHook(({ both }: { both: boolean }) => {
    useLiveLearning(first);
    useLiveLearning(both ? second : undefined);
    return useLearning();
  }, { initialProps: { both: true } });
  await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
  expect(FakeEventSource.all[0].url).toContain("after=5-0");

  act(() => emit("note", note("a"), "6-0"));
  expect(first).toHaveBeenCalledTimes(1);
  expect(second).toHaveBeenCalledTimes(1);
  expect(result.current.run?.clips[0]).toMatchObject({ status: "learned", note: "About a." });

  rerender({ both: false });
  expect(FakeEventSource.open).toHaveLength(1);
  act(() => emit("run", { run: runOf([], { status: "ready" }) }));
  await waitFor(() => expect(FakeEventSource.open).toHaveLength(0));
  unmount();
  expect(FakeEventSource.all).toHaveLength(1);
});

it("says that somebody watches, only while the page can be seen and the run goes on", async () => {
  vi.useFakeTimers();
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const told = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url) === "/api/style-learning/runs/run/watching")
    .map(([, init]) => JSON.parse(String(init?.body)) as { watcher: string; gone?: boolean });
  const show = (visible: boolean) => { hidden.mockReturnValue(!visible); document.dispatchEvent(new Event("visibilitychange")); };
  renderHook(() => useLiveLearning());
  await pass(100);
  expect(told()).toHaveLength(1);
  expect(told()[0].watcher).toMatch(/^[A-Za-z0-9-]{8,64}$/);
  await pass(15_000);
  expect(told()).toHaveLength(2);
  show(false);
  expect(told()[2]).toEqual({ watcher: told()[0].watcher, gone: true });
  await pass(60_000);
  expect(told()).toHaveLength(3);
  show(true);
  expect(told()[3]).toEqual(told()[0]);
  act(() => emit("run", { run: runOf([], { status: "ready" }) }));
  await pass(60_000);
  show(false);
  expect(told()).toHaveLength(4);
  hidden.mockRestore();
});

it("keeps what came in while an older answer was still on its way", async () => {
  const { result } = renderHook(() => { useLiveLearning(); return useLearning(); });
  await waitFor(() => expect(FakeEventSource.open).toHaveLength(1));
  const early = await answer();
  let deliver = (response: Response) => { void response; };
  answer = () => new Promise((resolve) => { deliver = resolve; });
  act(() => { void result.current.refresh(); });
  act(() => emit("note", note("a"), "7-0"));
  await act(async () => deliver(early));
  expect(result.current.run?.clips[0].note).toBe("About a.");
});

it("listens again after a stream was closed for good, from the last event it saw", async () => {
  renderHook(() => useLiveLearning());
  await waitFor(() => expect(FakeEventSource.open).toHaveLength(1));
  act(() => emit("note", note("a"), "8-3"));
  vi.useFakeTimers();
  const run = runOf([clip("a"), clip("b")]);
  answer = async () => Response.json({ enabled: true, run, after: "8-3" });
  const [source] = FakeEventSource.all;
  source.readyState = 2;
  act(() => source.onerror?.());
  await act(() => vi.advanceTimersByTimeAsync(1100));
  expect(FakeEventSource.all).toHaveLength(2);
  expect(FakeEventSource.all[1].url).toContain("after=8-3");
});
