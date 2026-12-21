import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_DOC_FX, captionKey, type EditDocument, type EditorState } from "@/lib/editor/document";
import { draft } from "@/lib/editor/document.test-fixture";
import * as renderMod from "@/lib/editor/render";
import { TextLayers } from "./text-layers";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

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
  const flush = () => {
    const batch = [...pending.entries()];
    pending.clear();
    for (const [, cb] of batch) cb(performance.now());
  };
  return { pending, flush };
}

function makeCanvasMock() {
  const byCanvas = new WeakMap<HTMLCanvasElement, { texts: string[]; fillRects: number }>();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
    let rec = byCanvas.get(this);
    if (!rec) {
      rec = { texts: [], fillRects: 0 };
      byCanvas.set(this, rec);
    }
    const target = rec;
    return {
      canvas: { width: this.width || 540, height: this.height || 960 },
      font: "44px sans-serif",
      fillStyle: "#FFFFFF",
      strokeStyle: "#000000",
      globalAlpha: 1,
      save: vi.fn(),
      restore: vi.fn(),
      scale: vi.fn(),
      translate: vi.fn(),
      clearRect: vi.fn(() => {
        target.texts.length = 0;
        target.fillRects = 0;
      }),
      fillRect: vi.fn(() => {
        target.fillRects += 1;
      }),
      beginPath: vi.fn(),
      roundRect: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      strokeText: vi.fn(),
      fillText: vi.fn((text: string) => {
        target.texts.push(text);
      }),
      measureText(this: { font: string }, text: string) {
        const px = Number.parseFloat(this.font) || 44;
        return { width: text.length * px * 0.5, fontBoundingBoxAscent: px * 0.9, fontBoundingBoxDescent: px * 0.3 };
      },
    } as unknown as CanvasRenderingContext2D;
  });
  return byCanvas;
}

const asset = {
  status: "ready",
  basis: "clip.mp4",
  duration: 3,
  width: 1080,
  height: 1920,
  fps: 24,
  hasAudio: true,
  hasLayout: false,
  waveform: [0.5],
  draft: { revision: 0, document: draft },
  original: draft,
  captionLooks: {
    boxed: {
      font: "TikTokSans-Regular",
      size: 54,
      color: "#FFFFFF",
      highlightColor: "#FACC15",
      emphasisColor: "#FACC15",
      strokeColor: null,
      strokeWidth: 0,
      backgroundColor: "#000000CC",
      shadow: false,
      wordBox: false,
      wordPop: false,
      uppercase: false,
      animation: "none",
    },
  },
} as unknown as EditorState;

describe("TextLayers paused redraws", () => {
  it("redraws paused captions when a bleep cue is removed without changing fx.disabled or fx.timing", () => {
    const { flush } = setupRafQueue();
    const records = makeCanvasMock();
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();

    const bleepedDoc: EditDocument = {
      ...draft,
      captions: { ...draft.captions, template: "default" },
      fx: {
        ...DEFAULT_DOC_FX,
        timing: "word",
        cues: [{ id: "b1", kind: "bleep", start: 0, end: 0.6, seed: 1, beat: "", origin: "auto", tone: true, cover: "none" }],
      },
    };
    const videoRef = { current: null as HTMLVideoElement | null };
    const sharedProps = {
      asset,
      time: 0.2,
      index: 0,
      playing: false,
      videoRef,
      update: vi.fn(),
      resolution: { width: 540, height: 960 },
    };

    const view = render(<TextLayers {...sharedProps} doc={bleepedDoc} />);
    act(() => flush());

    const canvases = view.container.querySelectorAll("canvas");
    const captionCanvas = canvases[1]!;
    expect(records.get(captionCanvas)?.texts).toContain("H****");
    expect(records.get(captionCanvas)?.texts).not.toContain("Hello");

    // Remove the bleep cue while preserving disabled/timing references.
    const unbleepedDoc: EditDocument = {
      ...bleepedDoc,
      fx: {
        ...bleepedDoc.fx!,
        cues: [],
      },
    };
    view.rerender(<TextLayers {...sharedProps} doc={unbleepedDoc} />);
    act(() => flush());

    expect(records.get(captionCanvas)?.texts).toContain("Hello");
    expect(records.get(captionCanvas)?.texts).not.toContain("H****");
  });

  it("redraws paused classic hook canvas when doc.captions.background toggles", () => {
    const { flush } = setupRafQueue();
    const records = makeCanvasMock();
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();

    const boxedDoc: EditDocument = {
      ...draft,
      hookTitle: "Headline",
      hookTiming: { start: 0, end: 3 },
      captions: { ...draft.captions, template: "boxed", background: true },
    };
    const videoRef = { current: null as HTMLVideoElement | null };
    const sharedProps = {
      asset,
      time: 0.5,
      index: 0,
      playing: false,
      videoRef,
      update: vi.fn(),
      resolution: { width: 540, height: 960 },
    };

    const view = render(<TextLayers {...sharedProps} doc={boxedDoc} />);
    act(() => flush());

    const hookCanvas = view.container.querySelectorAll("canvas")[0]!;
    expect(records.get(hookCanvas)?.texts).toContain("Headline");
    const boxedRects = records.get(hookCanvas)?.fillRects ?? 0;
    expect(boxedRects).toBeGreaterThan(0);

    // Turning off caption background removes the opaque box on the classic hook title.
    const unboxedDoc: EditDocument = {
      ...boxedDoc,
      captions: { ...boxedDoc.captions, background: false },
    };
    view.rerender(<TextLayers {...sharedProps} doc={unboxedDoc} />);
    act(() => flush());

    expect(records.get(hookCanvas)?.texts).toContain("Headline");
    expect(records.get(hookCanvas)?.fillRects).toBe(0);
  });

  it("measures selection geometry for the active overlapping caption group rather than an earlier group at group[0].start", () => {
    const { flush } = setupRafQueue();
    makeCanvasMock();
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();

    const baseOverlapDoc: EditDocument = {
      ...draft,
      segments: [{ id: "s1", start: 0, end: 3 }],
      captions: { ...draft.captions, wordsPerLine: 1, y: 0.5 },
      words: [
        { id: "a", start: 0, end: 1.0, text: "First", highlight: false },
        { id: "b", start: 0.5, end: 2.0, text: "Second", highlight: false },
      ],
    };
    const keyB = captionKey(baseOverlapDoc, [baseOverlapDoc.words[1]]);
    const overlapDoc: EditDocument = {
      ...baseOverlapDoc,
      captionTransforms: {
        [keyB]: { x: 0, y: 0.3, scale: 1 },
      },
    };
    const videoRef = { current: null as HTMLVideoElement | null };

    const view = render(
      <TextLayers
        doc={overlapDoc}
        asset={asset}
        time={1.5}
        index={0}
        playing={false}
        videoRef={videoRef}
        update={vi.fn()}
        resolution={{ width: 540, height: 960 }}
      />,
    );
    act(() => flush());

    const region = view.container.querySelector('button[aria-label*="Second"]') as HTMLElement | null;
    expect(region).not.toBeNull();
    const box = region!.closest("div[style]") as HTMLElement | null;
    expect(box).not.toBeNull();
    // Group B is centered at y = 0.5 + 0.3 = 80%, not group A's 50%.
    const topPct = Number.parseFloat(box!.style.top);
    const heightPct = Number.parseFloat(box!.style.height);
    const centerPct = topPct + heightPct / 2;
    expect(centerPct).toBeCloseTo(80, 0);
  });
});

describe("moving the title of a dynamic-edits draft", () => {
  it("saves the place the title was standing in, so the nudge is all that moves it", () => {
    const { flush } = setupRafQueue();
    makeCanvasMock();
    vi.spyOn(renderMod, "drawEditorTextLayer").mockImplementation(() => undefined);
    vi.spyOn(renderMod, "isEditorFontLoaded").mockReturnValue(true);
    vi.spyOn(renderMod, "loadEditorFont").mockResolvedValue();
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 1080, height: 1920, left: 0, top: 0, right: 1080, bottom: 1920, x: 0, y: 0, toJSON: () => ({}) });
    let doc: EditDocument = {
      ...draft, segments: [{ id: "s", start: 0, end: 3 }], hookTitle: "The big secret", fx: { ...DEFAULT_DOC_FX, progressBar: true },
      captions: { ...draft.captions, template: "default" },
    };
    const props = { asset, time: 1, index: 0, playing: false, videoRef: { current: null }, resolution: { width: 540, height: 960 },
      update: (change: (d: EditDocument) => EditDocument) => { doc = change(doc); } };
    const view = render(<TextLayers {...props} doc={doc} />);
    act(() => flush());
    const nudge = () => fireEvent.keyDown(view.getByRole("button", { name: /: The big secret$/ }), { key: "ArrowDown" });
    act(() => { nudge(); });
    const first = doc.textTransforms!.hook!;
    expect(first.anchor).toEqual({ top: expect.closeTo(0.11, 6), scale: 1 });
    expect(first.y).toBeGreaterThan(0);
    view.rerender(<TextLayers {...props} doc={doc} />);
    act(() => flush());
    act(() => { nudge(); });
    expect(doc.textTransforms!.hook!.anchor).toEqual(first.anchor);
    expect(doc.textTransforms!.hook!.y).toBeCloseTo(2 * first.y, 6);
  });
});
