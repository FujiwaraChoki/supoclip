import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EditDocument, EditorState } from "@/lib/editor/document";
import { draft } from "@/lib/editor/document.test-fixture";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Timeline } from "./timeline";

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
          cut={vi.fn()}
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
