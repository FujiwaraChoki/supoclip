import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EditDocument, EditorState } from "@/lib/editor/document";
import { draft } from "@/lib/editor/document.test-fixture";
import { TooltipProvider } from "@/components/ui/tooltip";
import { toast } from "sonner";
import { Timeline } from "./timeline";

vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { info: vi.fn(), error: vi.fn() }) }));

beforeEach(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Timeline zoomed scrubbing", () => {
  it("compensates for horizontal auto-scroll while dragging the playhead", () => {
    const doc: EditDocument = {
      ...draft,
      segments: [{ id: "s1", start: 0, end: 10 }],
    };
    const asset = {
      status: "ready",
      basis: "clip.mp4",
      duration: 10,
      width: 1080,
      height: 1920,
      fps: 24,
      hasAudio: true,
      hasLayout: false,
      waveform: Array.from({ length: 40 }, () => 0.5),
      draft: { revision: 0, document: doc },
      original: doc,
    } as unknown as EditorState;

    const seek = vi.fn();
    const select = vi.fn();
    const pause = vi.fn();
    const view = render(
      <TooltipProvider>
        <Timeline
          doc={doc}
          asset={asset}
          endpoint="/api/tasks/t/clips/c/editor"
          index={0}
          currentTime={0}
          mark={null}
          toggleMark={vi.fn()}
          select={select}
          seek={seek}
          pause={pause}
          update={vi.fn()}
          onTextDraft={vi.fn()}
          brollId={null}
          selectBroll={vi.fn()}
          addBroll={vi.fn()}
          fxCueId={null}
          selectFxCue={vi.fn()}
          openFxCue={vi.fn()}
          split={vi.fn()}
        />
      </TooltipProvider>,
    );

    const scroller = view.container.querySelector(".overflow-x-auto") as HTMLElement;
    expect(scroller).not.toBeNull();
    const lanes = scroller.firstElementChild as HTMLElement;
    expect(lanes).not.toBeNull();

    vi.spyOn(lanes, "getBoundingClientRect").mockReturnValue({
      left: 100,
      right: 1100,
      top: 0,
      bottom: 100,
      width: 1000,
      height: 100,
      x: 100,
      y: 0,
      toJSON: () => {},
    });

    // Ruler is the first child inside the lanes container and accepts scrub pointer events.
    const ruler = lanes.firstElementChild as HTMLElement;
    ruler.setPointerCapture = vi.fn();
    scroller.scrollLeft = 0;

    // Pointer down at clientX=230 -> (230 - 100) / 1000 * 10s = 1.3s.
    fireEvent.pointerDown(ruler, { button: 0, buttons: 1, clientX: 230, pointerId: 1 });
    expect(seek).toHaveBeenLastCalledWith(1.3);

    // Simulate horizontal auto-scroll right by 82px; keeping pointer at clientX=230 now targets 2.12s.
    scroller.scrollLeft = 82;
    fireEvent.pointerMove(ruler, { buttons: 1, clientX: 230, pointerId: 1 });
    expect(seek.mock.calls.at(-1)?.[0]).toBeCloseTo(2.12, 2);

    fireEvent.pointerUp(ruler, { pointerId: 1 });
  });
});

describe("Timeline cuts at the ends of the clip's footage", () => {
  // The studio holds exactly the footage the clip was made from: 0 to 10 s here, cut to 2-8.
  const doc: EditDocument = { ...draft, segments: [{ id: "s1", start: 2, end: 8 }] };
  const asset = {
    status: "ready", basis: "clip.mp4", duration: 10, width: 1080, height: 1920, fps: 24, hasAudio: false,
    hasLayout: false, waveform: [], draft: { revision: 0, document: doc }, original: doc,
  } as unknown as EditorState;

  function setup() {
    let current = doc;
    const update = vi.fn((change: (d: EditDocument) => EditDocument) => { current = change(current); });
    const view = render(
      <TooltipProvider>
        <Timeline
          doc={doc} asset={asset} endpoint="/api/tasks/t/clips/c/editor" index={0} currentTime={2} mark={null}
          toggleMark={vi.fn()} select={vi.fn()} seek={vi.fn()} pause={vi.fn()} update={update} onTextDraft={vi.fn()}
          brollId={null} selectBroll={vi.fn()} split={vi.fn()}
        />
      </TooltipProvider>,
    );
    return { view, update, segment: () => current.segments[0] };
  }

  beforeEach(() => vi.mocked(toast.info).mockClear());

  it("says why a typed cut can't go past the footage instead of silently snapping back", () => {
    const { segment } = setup();
    const out = screen.getByLabelText("Out point seconds");
    fireEvent.change(out, { target: { value: "13" } });
    fireEvent.blur(out);
    expect(segment().end).toBe(10);
    expect(toast.info).toHaveBeenCalledWith(
      "The clip's video ends here, so the cut can't go later. Cuts can shorten a clip, not extend it.",
      { id: "footage-limit" },
    );

    const inPoint = screen.getByLabelText("In point seconds");
    fireEvent.change(inPoint, { target: { value: "-2" } });
    fireEvent.blur(inPoint);
    expect(segment().start).toBe(0);
    expect(toast.info).toHaveBeenLastCalledWith(
      "The clip's video starts here, so the cut can't go earlier. Cuts can shorten a clip, not extend it.",
      { id: "footage-limit" },
    );
  });

  it("stays quiet for a cut inside the footage", () => {
    const { segment } = setup();
    const out = screen.getByLabelText("Out point seconds");
    fireEvent.change(out, { target: { value: "9.5" } });
    fireEvent.blur(out);
    expect(segment().end).toBe(9.5);
    expect(toast.info).not.toHaveBeenCalled();
  });

  it("explains once per drag when an edge is pulled past the footage", () => {
    const { view, segment } = setup();
    const lanes = (view.container.querySelector(".overflow-x-auto") as HTMLElement).firstElementChild as HTMLElement;
    // 600 px for the 6 s edit: 0.01 s per pixel.
    vi.spyOn(lanes, "getBoundingClientRect").mockReturnValue({
      left: 0, right: 600, top: 0, bottom: 100, width: 600, height: 100, x: 0, y: 0, toJSON: () => {},
    });
    const handle = screen.getByRole("button", { name: /^Segment 1/ }).querySelectorAll("span.cursor-ew-resize")[1] as HTMLElement;
    handle.setPointerCapture = vi.fn();
    fireEvent.pointerDown(handle, { button: 0, buttons: 1, clientX: 600, pointerId: 1 });
    // Out to 9 s: still inside the footage.
    fireEvent.pointerMove(handle, { buttons: 1, clientX: 700, pointerId: 1 });
    expect(segment().end).toBeCloseTo(9, 5);
    expect(toast.info).not.toHaveBeenCalled();
    // Pulled to where 11 s and then 12 s would be: held at 10 s, explained once.
    fireEvent.pointerMove(handle, { buttons: 1, clientX: 900, pointerId: 1 });
    fireEvent.pointerMove(handle, { buttons: 1, clientX: 1000, pointerId: 1 });
    expect(segment().end).toBe(10);
    expect(toast.info).toHaveBeenCalledTimes(1);
    fireEvent.pointerUp(handle, { pointerId: 1 });
  });
});
