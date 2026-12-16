import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { WallClip } from "./clip-wall";
import { useClipReview } from "./clip-review";

vi.mock("next-intl", () => ({ useTranslations: () => (key: string) => key }));
afterEach(() => vi.unstubAllGlobals());
const clips = [
  { id: "one", review_status: "kept" },
  { id: "two", review_status: "skipped" },
] as WallClip[];

it("goes through a finished review again once, including skipped clips", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({})));
  const { result } = renderHook(() => useClipReview("task", clips));
  act(() => result.current.start());
  expect(result.current.clip?.id).toBe("one");
  act(() => result.current.advance("skipped"));
  await waitFor(() => expect(result.current.clip?.id).toBe("two"));
  act(() => result.current.advance("kept"));
  await waitFor(() => expect(result.current.clip).toBeNull());
  expect(result.current.keptOnly).toBe(true);
  expect(result.current.visible.map(c => c.id)).toEqual(["two"]);
});

it("does not unexpectedly filter or reopen results when the user closes a slow review", async () => {
  let resolve!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(res => { resolve = res; })));
  const { result } = renderHook(() => useClipReview("task", [clips[0], { ...clips[1], review_status: null }]));
  act(() => result.current.start());
  act(() => result.current.advance("kept"));
  act(() => result.current.setFocus(null));
  await act(async () => resolve(Response.json({})));
  expect(result.current.kept).toHaveLength(2);
  expect(result.current.keptOnly).toBe(false);
  expect(result.current.clip).toBeNull();
});
