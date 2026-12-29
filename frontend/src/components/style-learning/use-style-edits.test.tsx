import { act, renderHook } from "@testing-library/react";
import { useCallback, useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { updateStyle, type LearnedStyle, type LearningRun } from "@/lib/style-learning";
import { useStyleEdits } from "./use-style-edits";

vi.mock("@/lib/style-learning", async (original) => ({ ...(await original<object>()), updateStyle: vi.fn() }));

const style: LearnedStyle = { id: "s1", position: 0, name: "Style 1", settings: { clip_length: "auto" }, logo: null, limits: [], kept: true, preset_id: null };
const run = { id: "r1", status: "ready", styles: [style], clips: [] } as unknown as LearningRun;
const failed = vi.fn();

/** The answers to `updateStyle`, given when the test says so. */
let answers: { changes: object; ok: () => void; fail: () => void }[] = [];
beforeEach(() => {
  answers = [];
  failed.mockClear();
  let server = style;
  vi.mocked(updateStyle).mockImplementation((_run, _id, changes) => new Promise((resolve, reject) => answers.push({
    changes, ok: () => { server = { ...server, ...changes }; resolve({ style: server }); }, fail: () => reject(new Error("no")),
  })));
});
const open = () => renderHook(() => {
  const [current, setCurrent] = useState(run);
  const change = useCallback((apply: (run: LearningRun) => LearningRun) => setCurrent(apply), []);
  return { style: current.styles[0], ...useStyleEdits(current, change, failed) };
});
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

describe("changing a learned style", () => {
  it("shows a change at once and puts it back when it couldn't be stored", async () => {
    const { result } = open();
    act(() => void result.current.edit("s1", { name: "Interviews" }));
    expect(result.current.style.name).toBe("Interviews");
    await flush();
    answers[0].fail();
    await flush();
    expect(result.current.style.name).toBe("Style 1");
    expect(failed).toHaveBeenCalledOnce();
  });

  it("puts back only the change that failed", async () => {
    const { result } = open();
    act(() => void result.current.edit("s1", { name: "Interviews" }));
    act(() => void result.current.edit("s1", { settings: { clip_length: "short" } }));
    await flush();
    answers[0].fail();
    await flush();
    answers[1].ok();
    await flush();
    expect(result.current.style).toMatchObject({ name: "Style 1", settings: { clip_length: "short" } });
  });

  it("keeps a newer change when an older one fails, and goes back to what is stored when that fails too", async () => {
    const { result } = open();
    act(() => void result.current.edit("s1", { name: "A" }));
    act(() => void result.current.edit("s1", { name: "B" }));
    act(() => void result.current.edit("s1", { name: "C" }));
    await flush();
    expect(answers).toHaveLength(1);
    answers[0].ok();
    await flush();
    expect(result.current.style.name).toBe("C");
    answers[1].fail();
    await flush();
    expect(result.current.style.name).toBe("C");
    const all = result.current.settled();
    answers[2].fail();
    await flush();
    expect(result.current.style.name).toBe("A");
    expect(await all).toBe(false);
    expect(await result.current.settled()).toBe(true);
  });
});
