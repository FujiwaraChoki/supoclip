import { expect, it, vi } from "vitest";
import { DEFAULT_DOC_FX, captionAt, type EditDocument } from "./document";
import { draft } from "./document.test-fixture";
import {
  drawEditorFrame,
  drawEditorTextLayer,
  formatHookEditorText,
  prepareTextDraft,
  textEditorLayout,
} from "./render";

function context() {
  return {
    font: "10px sans-serif",
    measureText(this: { font: string }, text: string) {
      const px = Number.parseFloat(this.font);
      return { width: text.length * px * .5, fontBoundingBoxAscent: px * .9, fontBoundingBoxDescent: px * .3 };
    },
  } as unknown as CanvasRenderingContext2D;
}

it.each(["hook", "captions"] as const)("uses the canvas font-height correction for the %s native caret", layer => {
  const layout = textEditorLayout(context(), { ...draft, hookTitle: "Editable title" }, 1080, 1920, .2, layer);
  const assPixels = layer === "hook" ? 44 : 54;
  expect(layout.fontSize).toBeCloseTo(assPixels / 1.2);
  expect(layout.lineHeight).toBeCloseTo(assPixels * 1.2);
});

it("keeps original word timings and highlights in an unchanged editing draft", () => {
  const before = structuredClone(draft);
  const scratch = prepareTextDraft(draft, .2, "captions", "Hello world today");
  expect(scratch.captionWords).toEqual(draft.words);
  expect(prepareTextDraft(draft, .2, "captions", "A revised phrase").captionWords?.map(word => word.text)).toEqual(["A", "revised", "phrase"]);
  expect(draft).toEqual(before);
});

it("balances hook editor lines without changing stored casing or eating a typed space", () => {
  const text = "Mixed Case Äpfel remain editable while typing ";
  const formatted = formatHookEditorText({ ...draft, captions: { ...draft.captions, uppercase: true } }, 1080, 1920, text);
  expect(formatted.replace(/\s+/g, " ")).toBe(text);
  expect(prepareTextDraft(draft, .2, "hook", formatted).hookText).toBe(text.trim());
});

it("draws Chinese captions without gaps, every outline under every character", () => {
  const calls: { kind: "outline" | "fill"; text: string; x: number }[] = [];
  const ctx = {
    canvas: { width: 1080, height: 1920 }, font: "54px sans-serif", filter: "none", globalAlpha: 1,
    save: vi.fn(), restore: vi.fn(), scale: vi.fn(), translate: vi.fn(), clearRect: vi.fn(), fillRect: vi.fn(),
    beginPath: vi.fn(), roundRect: vi.fn(), fill: vi.fn(), stroke: vi.fn(),
    strokeText: (text: string, x: number) => calls.push({ kind: "outline", text, x }),
    fillText: (text: string, x: number) => calls.push({ kind: "fill", text, x }),
    measureText: (text: string) => ({ width: text.length * 20, fontBoundingBoxAscent: 48, fontBoundingBoxDescent: 16 }),
  } as unknown as CanvasRenderingContext2D;
  const doc: EditDocument = {
    ...draft,
    segments: [{ id: "s1", start: 0, end: 3 }],
    captions: { ...draft.captions, wordsPerLine: 4, uppercase: false },
    words: ["今", "天", "用", "iPad"].map((text, i) => ({ id: text, start: i * 0.2, end: i * 0.2 + 0.2, text, highlight: false })),
  };
  drawEditorTextLayer(ctx, doc, 1080, 1920, 0.3, undefined, "captions");
  const fills = calls.filter((call) => call.kind === "fill");
  expect(fills.map((call) => call.text)).toEqual(["今", "天", "用", "iPad"]);
  expect(fills.slice(1).map((call, i) => call.x - fills[i].x)).toEqual([20, 20, 40]);
  expect(calls.map((call) => call.kind).lastIndexOf("outline")).toBeLessThan(calls.findIndex((call) => call.kind === "fill"));
  expect(textEditorLayout(ctx, doc, 1080, 1920, 0.3, "captions").lines).toEqual(["今天用 iPad"]);
});

it("renders and exports the same first-matching group as captionAt() when caption groups overlap", () => {
  const overlappingDoc: EditDocument = {
    ...draft,
    segments: [{ id: "s1", start: 0, end: 3 }],
    captions: { ...draft.captions, wordsPerLine: 1 },
    words: [
      { id: "a", start: 0, end: 2.0, text: "Alpha", highlight: false },
      { id: "b", start: 0.5, end: 1.0, text: "Beta", highlight: false },
    ],
  };

  const makeDrawCtx = () => {
    const drawn: string[] = [];
    const ctx = {
      canvas: { width: 1080, height: 1920 },
      font: "54px sans-serif",
      fillStyle: "#FFFFFF",
      strokeStyle: "#000000",
      filter: "none",
      globalAlpha: 1,
      save: vi.fn(),
      restore: vi.fn(),
      scale: vi.fn(),
      translate: vi.fn(),
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      beginPath: vi.fn(),
      roundRect: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      strokeText: vi.fn(),
      fillText: vi.fn((text: string) => drawn.push(text)),
      measureText(this: { font: string }, text: string) {
        const px = Number.parseFloat(this.font) || 54;
        return { width: text.length * px * 0.5, fontBoundingBoxAscent: px * 0.9, fontBoundingBoxDescent: px * 0.3 };
      },
    } as unknown as CanvasRenderingContext2D;
    return { ctx, drawn };
  };

  expect(captionAt(overlappingDoc, 0.7)?.map((w) => w.text)).toEqual(["Alpha"]);

  const preview = makeDrawCtx();
  drawEditorTextLayer(preview.ctx, overlappingDoc, 1080, 1920, 0.7, undefined, "captions");
  expect(preview.drawn).toContain("Alpha");
  expect(preview.drawn).not.toContain("Beta");

  const exported = makeDrawCtx();
  drawEditorFrame(exported.ctx, overlappingDoc, 1080, 1920, 0.7, () => {}, undefined, null, "all");
  expect(exported.drawn).toContain("Alpha");
  expect(exported.drawn).not.toContain("Beta");

  // Also preserves bleep censoring on the first-matching overlapping group.
  const bleepedDoc: EditDocument = {
    ...overlappingDoc,
    fx: {
      ...DEFAULT_DOC_FX,
      timing: "word",
      cues: [{ id: "bl1", kind: "bleep", start: 0, end: 0.8, seed: 1, beat: "", origin: "auto", tone: true, cover: "none" }],
    },
  };
  const bleeped = makeDrawCtx();
  drawEditorTextLayer(bleeped.ctx, bleepedDoc, 1080, 1920, 0.7, undefined, "captions");
  expect(bleeped.drawn).toContain("A****");
  expect(bleeped.drawn).not.toContain("Beta");
});
