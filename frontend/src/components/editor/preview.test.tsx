import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_DOC_FX, fxWarp, type EditDocument, type EditorState } from "@/lib/editor/document";
import { draft } from "@/lib/editor/document.test-fixture";
import * as renderMod from "@/lib/editor/render";
import type { FxCue } from "@/lib/fx/core/types";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Preview, editTimeAt, warpPlaybackStep } from "./preview";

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

const base = { seed: 1, beat: "", origin: "auto" as const };
const freeze = (at: number, hold: number): FxCue => ({ ...base, id: `f${at}`, kind: "freeze", start: at, end: at, hold, label: "" });
const slow = (start: number, end: number, rate: number): FxCue => ({ ...base, id: `s${start}`, kind: "speed", start, end, rate });
const doc = (cues: FxCue[], segments = [{ id: "a", start: 0, end: 4 }]): EditDocument => ({
  ...draft,
  segments,
  fx: { ...DEFAULT_DOC_FX, style: { ...DEFAULT_DOC_FX.style, intensity: "bold" }, cues },
});

describe("the warped preview clock (final time F is the master)", () => {
  const held = doc([freeze(1, 0.5)]);
  const warp = fxWarp(held);

  it("advances F by wall time and the preview speed while the video keeps up", () => {
    const tick = warpPlaybackStep(held, warp, 0.5, 0.1, 1, { index: 0, source: 0.6 });
    expect(tick).toMatchObject({ rate: 1, seek: false, ended: false, index: 0 });
    expect(tick.o).toBeCloseTo(0.6);
    expect(tick.e).toBeCloseTo(0.6);
    expect(warpPlaybackStep(held, warp, 0.5, 0.1, 2, { index: 0, source: 0.7 }).o).toBeCloseTo(0.7);
  });

  it("follows the video within a frame instead of seeking", () => {
    const tick = warpPlaybackStep(held, warp, 0.5, 0.1, 1, { index: 0, source: 0.62 });
    expect(tick.o).toBeCloseTo(0.62);
    expect(tick.seek).toBe(false);
  });

  it("holds a freeze: rate 0, the frozen frame, F keeps running for the whole hold", () => {
    const entering = warpPlaybackStep(held, warp, 0.95, 0.1, 1, { index: 0, source: 1.04 });
    expect(entering.rate).toBe(0);
    expect(entering.e).toBe(1);
    expect(entering.o).toBeCloseTo(1.05);       // never pulled past the hold by the running video
    expect(entering.seek).toBe(true);            // back onto the frozen frame
    const inside = warpPlaybackStep(held, warp, 1.2, 0.1, 1, { index: 0, source: 1 });
    expect(inside).toMatchObject({ rate: 0, e: 1, seek: false });
    expect(inside.o).toBeCloseTo(1.3);
    const after = warpPlaybackStep(held, warp, 1.45, 0.1, 1, { index: 0, source: 1 });
    expect(after.rate).toBe(1);
    expect(after.e).toBeCloseTo(1.05);
  });

  it("sets the playback rate inside a speed ramp", () => {
    const ramp = doc([slow(2, 3, 0.5)]);
    const w = fxWarp(ramp);
    const tick = warpPlaybackStep(ramp, w, 2.5, 0.1, 1, { index: 0, source: 2.3 });
    expect(tick.rate).toBeCloseTo(0.5);
    expect(tick.e).toBeCloseTo(2.3);
    expect(tick.seek).toBe(false);
  });

  it("re-seeks when the video drifts more than a frame, and jumps segments", () => {
    expect(warpPlaybackStep(held, warp, 0.5, 0.1, 1, { index: 0, source: 0.4 }).seek).toBe(true);
    const cut = doc([freeze(0.5, 0.2)], [{ id: "a", start: 0, end: 2 }, { id: "b", start: 5, end: 7 }]);
    const w = fxWarp(cut);
    const tick = warpPlaybackStep(cut, w, 2.2, 0.02, 1, { index: 0, source: 2.01 });
    expect(tick.index).toBe(1);
    expect(tick.source).toBeCloseTo(5.01);   // F follows the video (within a frame), then jumps the cut
    expect(tick.seek).toBe(true);
    expect(warpPlaybackStep(cut, w, 2.2, 0.02, 1, null).seek).toBe(false);   // still seeking: no new seek
  });

  it("ends at the final duration and caps long pauses between ticks", () => {
    const end = warpPlaybackStep(held, warp, warp.outDuration - 0.01, 0.1, 1, { index: 0, source: 3.99 });
    expect(end.ended).toBe(true);
    expect(end.o).toBe(warp.outDuration);
    expect(warpPlaybackStep(held, warp, 0, 5, 1, null).o).toBeCloseTo(0.25);
  });
});

it("finds the edit time of a source time, preferring the playing segment", () => {
  const repeated = { ...draft, segments: [{ id: "a", start: 0, end: 2 }, { id: "b", start: 0, end: 2 }] };
  expect(editTimeAt(repeated, 1, 0.5)).toBeCloseTo(2.5);
  expect(editTimeAt(repeated, 0, 0.5)).toBeCloseTo(0.5);
  const cut = { ...draft, segments: [{ id: "a", start: 0, end: 1 }, { id: "b", start: 3, end: 4 }] };
  expect(editTimeAt(cut, 0, 3.5)).toBeCloseTo(1.5);
});

describe("Preview animation loop & paused redraws", () => {
  function setupRafQueue() {
    let nextId = 1;
    const pending = new Map<number, FrameRequestCallback>();
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      const id = nextId++;
      pending.set(id, cb);
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation((id) => {
      pending.delete(id);
    });
    const flushOneWave = () => {
      const batch = [...pending.entries()];
      pending.clear();
      for (const [, cb] of batch) cb(performance.now());
    };
    return { pending, flushOneWave };
  }

  function mockCanvasContext() {
    const ctx = {
      canvas: { width: 540, height: 960 },
      save: vi.fn(),
      restore: vi.fn(),
      scale: vi.fn(),
      translate: vi.fn(),
      setTransform: vi.fn(),
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      drawImage: vi.fn(),
      fillText: vi.fn(),
      strokeText: vi.fn(),
      measureText: vi.fn(() => ({ width: 20, fontBoundingBoxAscent: 10, fontBoundingBoxDescent: 2 })),
      getTransform: vi.fn(() => ({ a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 })),
      beginPath: vi.fn(),
      roundRect: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      filter: "none",
      font: "16px sans-serif",
      fillStyle: "#000",
      strokeStyle: "#000",
      globalAlpha: 1,
    } as unknown as CanvasRenderingContext2D;
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(ctx);
    return ctx;
  }

  const baseAsset = {
    status: "ready",
    basis: "clip.mp4",
    duration: 4,
    width: 1080,
    height: 1920,
    fps: 24,
    hasAudio: true,
    hasLayout: false,
    waveform: [0.5, 0.5],
    draft: { revision: 0, document: draft },
    original: draft,
  } as unknown as EditorState;

  it("keeps exactly one animation loop across segment boundaries and cancels cleanly on pause and unmount", () => {
    const { pending, flushOneWave } = setupRafQueue();
    mockCanvasContext();
    vi.spyOn(renderMod, "drawEditorFrame").mockImplementation(() => {});
    vi.spyOn(renderMod, "drawEditorTextLayer").mockImplementation(() => {});
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();

    const cutDoc: EditDocument = {
      ...draft,
      segments: [
        { id: "s1", start: 0, end: 1 },
        { id: "s2", start: 2, end: 3 },
      ],
    };
    const videoRef = { current: null as HTMLVideoElement | null };
    const select = vi.fn();
    const onTime = vi.fn();
    const update = vi.fn();

    const view = render(
      <TooltipProvider>
        <Preview
          doc={cutDoc}
          asset={baseAsset}
          endpoint="/api/tasks/t/clips/c/editor"
          videoRef={videoRef}
          segmentIndex={0}
          time={0.995}
          seekRequest={{ time: 0.995, nonce: 0 }}
          select={select}
          onTime={onTime}
          navigate={vi.fn()}
          update={update}
          tab="captions"
        />
      </TooltipProvider>,
    );

    const video = view.container.querySelector("video")!;
    let isPaused = true;
    Object.defineProperty(video, "readyState", { configurable: true, value: 4 });
    Object.defineProperty(video, "paused", { configurable: true, get: () => isPaused });
    Object.defineProperty(video, "ended", { configurable: true, value: false });
    Object.defineProperty(video, "videoWidth", { configurable: true, value: 1080 });
    Object.defineProperty(video, "videoHeight", { configurable: true, value: 1920 });
    video.play = vi.fn(async () => {
      isPaused = false;
    });
    video.pause = vi.fn(() => {
      isPaused = true;
    });

    // Clear initial paused draw callbacks before starting playback.
    act(() => flushOneWave());
    expect(pending.size).toBe(0);

    // Start playback; Preview + TextLayers each own at most one rAF callback (2 total).
    isPaused = false;
    video.currentTime = 0.995;
    act(() => {
      fireEvent.play(video);
    });
    const playingBaseline = pending.size;
    expect(playingBaseline).toBeLessThanOrEqual(2);

    // Cross the cut boundary repeatedly; pending rAF count must never multiply.
    for (let i = 0; i < 6; i++) {
      video.currentTime = 0.995;
      act(() => flushOneWave());
      expect(pending.size).toBe(playingBaseline);
    }
    expect(select).toHaveBeenCalledWith(1);

    // Pause stops the playback loop cleanly (after paused single draw runs).
    isPaused = true;
    act(() => {
      fireEvent.pause(video);
    });
    act(() => flushOneWave());
    expect(pending.size).toBe(0);

    // Restart and unmount directly while playing: zero callbacks may survive unmount.
    isPaused = false;
    act(() => {
      fireEvent.play(video);
    });
    expect(pending.size).toBeGreaterThan(0);
    view.unmount();
    expect(pending.size).toBe(0);
  });

  it("redraws paused preview frames when FX hook title or timing changes under a classic caption template", () => {
    const { flushOneWave } = setupRafQueue();
    mockCanvasContext();
    const drawFrame = vi.spyOn(renderMod, "drawEditorFrame").mockImplementation(() => {});
    vi.spyOn(renderMod, "drawEditorTextLayer").mockImplementation(() => {});
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();
    vi.spyOn(renderMod, "loadEditorFxResources").mockResolvedValue();

    const fxDoc: EditDocument = {
      ...draft,
      hookTitle: "Initial hook",
      hookTiming: { start: 0, end: 2 },
      captions: { ...draft.captions, template: "default" },
      fx: {
        ...DEFAULT_DOC_FX,
        style: { ...DEFAULT_DOC_FX.style, intensity: "bold" },
        cues: [{ ...base, id: "st1", kind: "sticker", start: 0.2, end: 1.5, sticker: "text", text: "WAIT" }],
      },
    };
    const videoRef = { current: null as HTMLVideoElement | null };
    const props = {
      asset: baseAsset,
      endpoint: "/api/tasks/t/clips/c/editor",
      videoRef,
      segmentIndex: 0,
      time: 0.5,
      seekRequest: { time: 0.5, nonce: 0 },
      select: vi.fn(),
      onTime: vi.fn(),
      navigate: vi.fn(),
      update: vi.fn(),
      tab: "captions" as const,
    };

    const view = render(
      <TooltipProvider>
        <Preview {...props} doc={fxDoc} />
      </TooltipProvider>,
    );
    const video = view.container.querySelector("video")!;
    Object.defineProperty(video, "readyState", { configurable: true, value: 4 });
    Object.defineProperty(video, "paused", { configurable: true, value: true });

    act(() => flushOneWave());
    const afterMount = drawFrame.mock.calls.length;
    expect(afterMount).toBeGreaterThan(0);

    // Changing hookTitle / hookTiming while paused must trigger a redraw when FX is active.
    const updatedFxDoc: EditDocument = {
      ...fxDoc,
      hookTitle: "Updated hook title",
      hookTiming: { start: 0, end: 3 },
    };
    view.rerender(
      <TooltipProvider>
        <Preview {...props} doc={updatedFxDoc} />
      </TooltipProvider>,
    );
    act(() => flushOneWave());
    expect(drawFrame.mock.calls.length).toBeGreaterThan(afterMount);
    expect(drawFrame.mock.calls.at(-1)?.[1].hookTitle).toBe("Updated hook title");
  });

  it("updates FX audio controller when transcript word timings change during playback with active music", async () => {
    setupRafQueue();
    mockCanvasContext();
    vi.spyOn(renderMod, "drawEditorFrame").mockImplementation(() => {});
    vi.spyOn(renderMod, "drawEditorTextLayer").mockImplementation(() => {});
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();
    vi.spyOn(renderMod, "loadEditorFxResources").mockResolvedValue();

    const setDocument = vi.fn();
    const fxAudioController = {
      setDocument,
      start: vi.fn(),
      stop: vi.fn(),
      dispose: vi.fn(),
    };
    const fxAudio = vi.fn(() => fxAudioController);

    // Stub AudioContext so Preview initializes audioRef and fxAudio on play.
    class MockAudioContext {
      state = "running";
      destination = {};
      createMediaElementSource() {
        return { connect: vi.fn() };
      }
      createGain() {
        return { gain: { value: 1 }, connect: vi.fn() };
      }
      resume() {
        return Promise.resolve();
      }
      close() {
        return Promise.resolve();
      }
    }
    vi.stubGlobal("AudioContext", MockAudioContext);

    const musicDoc: EditDocument = {
      ...draft,
      fx: {
        ...DEFAULT_DOC_FX,
        style: { ...DEFAULT_DOC_FX.style, intensity: "bold" },
        music: { mood: "chill", bed: "lofi", gain_db: -18, duck_db: -8, attack: 0.1, release: 0.3, offset: 0, fade_in: 0.5, fade_out: 0.5 },
      },
    };
    const videoRef = { current: null as HTMLVideoElement | null };
    const props = {
      asset: baseAsset,
      endpoint: "/api/tasks/t/clips/c/editor",
      videoRef,
      segmentIndex: 0,
      time: 0.2,
      seekRequest: { time: 0.2, nonce: 0 },
      select: vi.fn(),
      onTime: vi.fn(),
      navigate: vi.fn(),
      update: vi.fn(),
      tab: "captions" as const,
      fxAudio,
    };

    const view = render(
      <TooltipProvider>
        <Preview {...props} doc={musicDoc} />
      </TooltipProvider>,
    );
    const video = view.container.querySelector("video")!;
    let isPaused = true;
    Object.defineProperty(video, "readyState", { configurable: true, value: 4 });
    Object.defineProperty(video, "paused", { configurable: true, get: () => isPaused });
    video.play = vi.fn(async () => {
      isPaused = false;
      fireEvent.play(video);
    });
    video.pause = vi.fn(() => {
      isPaused = true;
    });
    const playBtn = view.getByRole("button", { name: "Play" });
    await act(async () => {
      fireEvent.click(playBtn);
    });
    expect(fxAudio).toHaveBeenCalledTimes(1);
    setDocument.mockClear();

    const editedWordsDoc: EditDocument = {
      ...musicDoc,
      words: musicDoc.words.map((w, i) => (i === 0 ? { ...w, start: 0.1, end: 0.8 } : w)),
    };
    view.rerender(
      <TooltipProvider>
        <Preview {...props} doc={editedWordsDoc} />
      </TooltipProvider>,
    );
    expect(setDocument).toHaveBeenCalledWith(editedWordsDoc);
    vi.unstubAllGlobals();
  });

  it("reframes by dragging only where the picture can move, and says so when it can't", () => {
    setupRafQueue();
    mockCanvasContext();
    vi.spyOn(renderMod, "drawEditorFrame").mockImplementation(() => {});
    vi.spyOn(renderMod, "drawEditorTextLayer").mockImplementation(() => {});
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();
    // A generated clip: landscape source, with the generated 9:16 layout the studio opens on.
    const asset = { ...baseAsset, width: 1920, height: 1080, hasLayout: true } as unknown as EditorState;
    const generated: EditDocument = { ...draft, framing: { ...draft.framing, fit: "auto" } };
    const update = vi.fn();
    const onReframeBlocked = vi.fn();
    const props = {
      asset, endpoint: "/api/tasks/t/clips/c/editor", videoRef: { current: null as HTMLVideoElement | null },
      segmentIndex: 0, time: 0, seekRequest: { time: 0, nonce: 0 }, select: vi.fn(), onTime: vi.fn(),
      navigate: vi.fn(), update, tab: "framing" as const, onReframeBlocked,
    };
    const view = render(<TooltipProvider><Preview {...props} doc={generated} /></TooltipProvider>);
    const drag = (canvas: HTMLElement) => {
      canvas.setPointerCapture = vi.fn();
      vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue({
        left: 0, right: 270, top: 0, bottom: 480, width: 270, height: 480, x: 0, y: 0, toJSON: () => {},
      });
      fireEvent.pointerDown(canvas, { clientX: 135, clientY: 240, pointerId: 1 });
      fireEvent.pointerMove(canvas, { clientX: 95, clientY: 240, pointerId: 1 });
      fireEvent.pointerUp(canvas, { pointerId: 1 });
    };

    // The generated layout fills the frame: no promise that dragging reframes, and a drag explains itself.
    expect(view.queryByText("Drag the video to reframe · captions stay in place")).toBeNull();
    expect(view.getByText("Generated layout · choose “Reframe by hand” to move the video")).toBeInTheDocument();
    const canvas = view.getByLabelText("Edited video preview");
    expect(canvas.className).not.toContain("cursor-move");
    expect(view.container.querySelector("video")!.getAttribute("src")).toContain("/media/layout.mp4");
    drag(canvas);
    expect(onReframeBlocked).toHaveBeenCalledExactlyOnceWith(true);
    expect(update).not.toHaveBeenCalled();

    // Taken over by hand, the whole source is back and the same drag moves it.
    const manual: EditDocument = { ...generated, framing: { ...generated.framing, fit: "cover" } };
    view.rerender(<TooltipProvider><Preview {...props} doc={manual} /></TooltipProvider>);
    expect(view.getByText("Drag the video to reframe · captions stay in place")).toBeInTheDocument();
    expect(view.container.querySelector("video")!.getAttribute("src")).toContain("/media/clean.mp4");
    const movable = view.getByLabelText("Edited video preview");
    expect(movable.className).toContain("cursor-move");
    drag(movable);
    expect(onReframeBlocked).toHaveBeenCalledTimes(1);
    expect(update).toHaveBeenCalled();
    const change = update.mock.calls.at(-1)![0] as (doc: EditDocument) => EditDocument;
    // Dragging left shows more of the right-hand side of the source.
    expect(change(manual).framing.x).toBeGreaterThan(0.5);
    expect(change(manual).framing.y).toBe(0.5);
  });
});
