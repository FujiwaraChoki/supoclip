import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { draft } from "@/lib/editor/document.test-fixture";
import type { EditDocument, MotionGraphic } from "@/lib/editor/document";
import { MotionGraphics } from "./motion-graphics";
import { editorRequest } from "./use-editor";

vi.mock("./use-editor", () => ({ editorRequest: vi.fn() }));
const request = vi.mocked(editorRequest);
const graphics: MotionGraphic[] = [
  { kind: "counter", id: "count", start: 0.1, end: 1.5, text: "3,000" },
  { kind: "zoom", id: "zoom", start: 2, end: 2.5, text: "" },
];

beforeEach(() => request.mockReset());

function setup(initial: EditDocument = draft) {
  let current = initial;
  const update = vi.fn((change: (doc: EditDocument) => EditDocument) => { current = change(current); });
  const seek = vi.fn();
  const panel = () => (
    <MotionGraphics doc={current} endpoint="/editor" basis="clip.mp4" duration={3} time={0} seek={seek} update={update} />
  );
  const view = render(panel());
  return {
    ...view, seek, update, refresh: () => view.rerender(panel()), current: () => current,
    generate: () => fireEvent.click(screen.getByRole("button", { name: /Auto-generate|Regenerate all/ })),
  };
}

it("generates an undoable set from the current draft and previews the first graphic", async () => {
  request.mockResolvedValueOnce({ motionGraphics: graphics });
  const view = setup();
  await act(async () => { view.generate(); });
  expect(request).toHaveBeenCalledWith(
    "/editor/motion-graphics", "POST", { basis: "clip.mp4", document: draft }, expect.any(AbortSignal),
  );
  expect(view.update).toHaveBeenCalledTimes(1);
  expect(view.current()).toEqual({ ...draft, motionGraphics: graphics });
  expect(view.seek).toHaveBeenCalledWith(0.8);
});

it("preserves other edits and ignores suggestions if the draft changed during generation", async () => {
  let resolve!: (value: unknown) => void;
  request.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  const view = setup();
  view.generate();
  view.update(current => ({ ...current, volume: 0.5 }));
  await act(async () => resolve({ motionGraphics: graphics }));
  expect(view.current()).toEqual({ ...draft, volume: 0.5 });
  expect(screen.getByRole("status")).toHaveTextContent(/draft changed/);
  expect(view.seek).not.toHaveBeenCalled();
});

it("cancels an outstanding suggestion on unmount", async () => {
  let resolve!: (value: unknown) => void;
  request.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  const view = setup();
  view.generate();
  view.unmount();
  await act(async () => resolve({ motionGraphics: graphics }));
  expect(request.mock.calls[0][3]?.aborted).toBe(true);
  expect(view.update).not.toHaveBeenCalled();
});

it("keeps manual edits if generation fails or has no suggestions", async () => {
  const view = setup({ ...draft, motionGraphics: graphics });
  request.mockResolvedValueOnce({ motionGraphics: [] }).mockRejectedValueOnce(new Error());
  await act(async () => { view.generate(); });
  expect(screen.getByRole("status")).toHaveTextContent(/No suitable moments/);
  await act(async () => { view.generate(); });
  expect(screen.getByRole("status")).toHaveTextContent(/Couldn’t generate/);
  expect(view.update).not.toHaveBeenCalled();
});

it("bounds source timing to neighboring graphics, minimum duration and source length", () => {
  const view = setup({ ...draft, motionGraphics: graphics });
  fireEvent.click(screen.getByRole("button", { name: /Punch-in zoom/ }));
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  function changeTime(edge: string, value: string) {
    const input = screen.getByLabelText(edge);
    fireEvent.change(input, { target: { value } });
    fireEvent.blur(input);
    view.refresh();
    return view.current().motionGraphics![1];
  }
  expect(changeTime("Start (s)", "0").start).toBe(1.5);
  expect(changeTime("End (s)", "0").end).toBeCloseTo(1.7);
  expect(changeTime("End (s)", "8").end).toBe(3);
  expect(changeTime("End (s)", "").end).toBe(3);
  expect(view.current().motionGraphics![0]).toEqual(graphics[0]);
});

it("keeps hidden graphics editable and previews only footage surviving the cut", () => {
  const view = setup({ ...draft, motionGraphics: graphics, segments: [{ id: "kept", start: 1, end: 2.1 }] });
  fireEvent.click(screen.getByRole("button", { name: /Punch-in zoom.*Outside/ }));
  expect(view.seek).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  expect(view.seek).toHaveBeenCalledWith(1.25);
  fireEvent.change(screen.getByLabelText("Counter"), { target: { value: "" } });
  expect(view.current().motionGraphics![0].text).toBe("3,000");
  fireEvent.change(screen.getByLabelText("Counter"), { target: { value: "5,000" } });
  expect(view.current().motionGraphics![0].text).toBe("5,000");
  fireEvent.click(screen.getByRole("button", { name: "Remove graphic 2" }));
  expect(view.current().motionGraphics).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Remove all" }));
  expect(view.current().motionGraphics).toEqual([]);
});

it("explains why silent footage cannot generate graphics", () => {
  setup({ ...draft, words: [] });
  expect(screen.getByRole("button", { name: "Auto-generate" })).toBeDisabled();
  expect(screen.getByText(/Add words/)).toBeVisible();
});

it("shows playback time and applies timing changes to the source after trimming the opening", () => {
  const view = setup({ ...draft, motionGraphics: graphics, segments: [{ id: "kept", start: 1, end: 3 }] });
  fireEvent.click(screen.getByRole("button", { name: /Punch-in zoom/ }));
  const start = screen.getByLabelText("Start (s)");
  expect(start).toHaveValue(1);
  expect(screen.getByLabelText("End (s)")).toHaveValue(1.5);
  fireEvent.change(start, { target: { value: "1.14" } });
  fireEvent.blur(start);
  expect(view.current().motionGraphics![1].start).toBeCloseTo(2.14);
});

it("disables automatic graphics when the cut removes every spoken word", () => {
  setup({ ...draft, segments: [{ id: "tail", start: 2.6, end: 3 }] });
  expect(screen.getByText(/Restore a section with speech/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Auto-generate" })).toBeDisabled();
});

it("keeps the last visible piece when a cut crosses the same graphic", () => {
  const view = setup({
    ...draft,
    motionGraphics: [{ ...graphics[0], end: 2.8 }],
    segments: [{ id: "intro", start: 0, end: 1 }, { id: "tail", start: 2, end: 3 }],
  });
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  const end = screen.getByLabelText("End (s)");
  expect(screen.getByLabelText("Start (s)")).toHaveValue(0.1);
  expect(end).toHaveValue(1.8);
  fireEvent.change(end, { target: { value: "1.80" } });
  fireEvent.blur(end);
  expect(view.current().motionGraphics![0].end).toBeCloseTo(2.8);
  fireEvent.change(end, { target: { value: "1.50" } });
  fireEvent.blur(end);
  expect(view.current().motionGraphics![0].end).toBeCloseTo(2.5);
  view.refresh();
  expect(end).toHaveValue(1.5);
});

it.each([0, 2])("uses a shared source range when the next shot goes back in time from %ss", (first) => {
  const view = setup({
    ...draft,
    motionGraphics: [{ ...graphics[0], end: 2.8 }],
    segments: [{ id: "first", start: first, end: first + 1 }, { id: "repeat", start: 0, end: 1 }],
  });
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  expect(screen.getByText(/original times/)).toBeVisible();
  expect(screen.getByLabelText("Start (s)")).toHaveValue(0.1);
  const end = screen.getByLabelText("End (s)");
  expect(end).toHaveValue(2.8);
  fireEvent.change(end, { target: { value: "2.60" } });
  fireEvent.blur(end);
  expect(view.current().motionGraphics![0].end).toBe(2.6);
});

it("ends at the outgoing shot when a time lands exactly on a cut", () => {
  const view = setup({
    ...draft,
    motionGraphics: [graphics[0]],
    segments: [{ id: "intro", start: 0, end: 1 }, { id: "tail", start: 2, end: 3 }],
  });
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  const end = screen.getByLabelText("End (s)");
  expect(end).toHaveValue(1);
  fireEvent.change(end, { target: { value: "1.00" } });
  fireEvent.blur(end);
  expect(view.current().motionGraphics![0].end).toBeCloseTo(1);
});

it("keeps edit times across fractional cuts", () => {
  setup({
    ...draft, motionGraphics: [{ ...graphics[0], start: .2, end: 1.2 }],
    segments: [{ id: "first", start: 0, end: .6 }, { id: "last", start: .8, end: 1.3 }],
  });
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  expect(screen.queryByText(/several shots/)).toBeNull();
  expect(screen.getByLabelText("End (s)")).toHaveValue(1);
});

it.each([
  [2.1, 3, "End", 1.01, 3],
  [2.1, 2.6, "End", 1.5, 3],
  [.4, .9, "Start", .5, 0],
  [.2, .8, "End", .5, .4],
] as const)("limits %s–%s at a backward cut when setting %s to %s", (start, end, edge, seconds, expected) => {
  const view = setup({
    ...draft, motionGraphics: [{ ...graphics[0], start, end }],
    segments: [{ id: "late", start: 2, end: 3 }, { id: "early", start: 0, end: 1 }],
  });
  fireEvent.click(screen.getByRole("button", { name: /3,000/ }));
  const input = screen.getByLabelText(edge + " (s)");
  fireEvent.change(input, { target: { value: String(seconds) } });
  fireEvent.blur(input);
  expect(view.current().motionGraphics![0][edge === "Start" ? "start" : "end"]).toBeCloseTo(expected);
});
