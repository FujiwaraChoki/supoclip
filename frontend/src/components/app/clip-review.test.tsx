import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { WallClip } from "./clip-wall";
import { useClipReview } from "./clip-review";

vi.mock("next-intl", () => ({ useTranslations: () => (key: string) => key }));
afterEach(() => vi.unstubAllGlobals());
const clips = [
  { id: "one", review_status: "kept" },
  { id: "two", review_status: "skipped" },
] as WallClip[];

it("navigates without writing and preserves old selections until explicitly changed", async () => {
  const patch = vi.fn(async () => Response.json({}));
  vi.stubGlobal("fetch", patch);
  const { result } = renderHook(() => useClipReview("task", clips));
  act(() => result.current.start());
  expect(result.current.clip?.id).toBe("one");
  act(() => result.current.navigate(1));
  expect(result.current.clip?.id).toBe("two");
  expect(patch).not.toHaveBeenCalled();
  await act(() => result.current.toggle(result.current.clip));
  expect(result.current.clip?.id).toBe("two");
  expect(result.current.kept).toHaveLength(2);
  act(() => result.current.setFilter(true));
  await act(() => result.current.toggle(result.current.clip));
  expect(result.current.clip?.id).toBe("one");
  await act(() => result.current.toggle(result.current.clip));
  expect(result.current.keptOnly).toBe(false);
  expect(result.current.visible).toHaveLength(2);
  expect(result.current.clip).toBeNull();
});

it("does not unexpectedly filter or reopen results when the user closes a slow review", async () => {
  let resolve!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(res => { resolve = res; })));
  const { result } = renderHook(() => useClipReview("task", [clips[0], { ...clips[1], review_status: null }]));
  act(() => result.current.start());
  act(() => { void result.current.toggle(clips[1]); });
  act(() => result.current.setFocus(null));
  await act(async () => resolve(Response.json({})));
  expect(result.current.kept).toHaveLength(2);
  expect(result.current.keptOnly).toBe(false);
  expect(result.current.clip).toBeNull();
});
