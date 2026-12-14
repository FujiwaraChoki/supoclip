import { censoredWords } from "@/lib/fx/core/censor";
import { clamp, mappedBleepSpans, renderSegments, textTransform, type EditDocument, type MotionGraphic } from "./document";

const mapped = new WeakMap<EditDocument, MotionGraphic[]>();

/** The same source occurrence can play twice. A split without a jump stays continuous. */
export function mappedMotionGraphics(doc: EditDocument): MotionGraphic[] {
  const cached = mapped.get(doc);
  if (cached) return cached;
  let cursor = 0;
  const result: MotionGraphic[] = [];
  for (const segment of renderSegments(doc.segments)) {
    for (const cue of doc.motionGraphics ?? []) {
      const start = Math.max(segment.start, cue.start), end = Math.min(segment.end, cue.end);
      if (end - start >= 0.2 - 1e-9) {
        result.push({ ...cue, start: cursor + start - segment.start, end: cursor + end - segment.start });
      }
    }
    cursor += segment.end - segment.start;
  }
  const spans = mappedBleepSpans(doc);
  const graphics = spans.length ? censoredWords(result, spans) : result;
  mapped.set(doc, graphics);
  return graphics;
}

export function motionAt(doc: EditDocument, time: number) {
  if (!doc.motionGraphics?.length) return undefined;
  return mappedMotionGraphics(doc).find(cue => time >= cue.start && time < cue.end);
}

export function motionZoom(cue: MotionGraphic, time: number) {
  const edge = Math.min(0.24, (cue.end - cue.start) / 3);
  const p = clamp(Math.min(time - cue.start, cue.end - time) / edge, 0, 1);
  return 1 + 0.09 * p * (2 - p);
}

// Mirror the ASS templates in media/motion_graphics.py. Keep separators and
// affixes as spoken. Ambiguous values simply enter at their final value.
export function counterText(text: string, progress: number) {
  if (progress >= 1) return text;
  const match = /^([^0-9]*)([0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})([^0-9]*)$/.exec(text);
  if (!match) return text;
  const [, prefix, digits, suffix] = match;
  const value = Math.round(Number(digits.replaceAll(",", "")) * (1 - (1 - progress) ** 3));
  return prefix + (digits.includes(",") ? value.toLocaleString("en-US") : String(value)) + suffix;
}

export function drawMotionGraphic(
  ctx: CanvasRenderingContext2D, cue: MotionGraphic, time: number, width: number,
  height: number, font: string, captionY: number,
) {
  if (cue.kind === "zoom" || time < cue.start || time >= cue.end) return;
  const span = cue.end - cue.start;
  const elapsed = time - cue.start;
  const progress = Math.min(1, elapsed / Math.min(0.48, span * 0.45));
  const enter = 1 - (1 - Math.min(1, progress * 2)) ** 3;
  const exit = clamp((cue.end - time) / Math.min(0.16, span * 0.25), 0, 1);
  const unit = Math.min(width, height) / 1080;
  const tall = height > width * 1.2;
  const y = captionY >= 0.68 ? Math.min(tall ? 0.60 : 0.50, captionY - 0.14) : 0.82;
  const callout = cue.kind === "callout", counter = cue.kind === "counter";
  const accent = counter ? "#D4FA65" : cue.kind === "list" ? "#C7B5FF" : "#72EFCD";
  const ink = "#131422";
  const label = cue.text.trim().replace(/\s+/g, " ");
  const iconWidth = counter || callout ? 0 : 112;
  ctx.save();
  ctx.globalAlpha *= Math.min(1, progress * 5, exit);
  ctx.translate(width / 2, height * y + unit * (50 * (1 - enter) + 15 * (1 - exit)));
  ctx.scale(unit, unit);
  const fontName = `"Editor-${font}", sans-serif`;
  ctx.font = `100px ${fontName}`;
  const metrics = ctx.measureText("A");
  const fontRatio = 100 / ((metrics.fontBoundingBoxAscent + metrics.fontBoundingBoxDescent) || 100);
  const maxText = Math.min(1150, width / unit * 0.84) - iconWidth - 100;
  const px = Math.min(counter ? 158 : 124, maxText * 100 / Math.max(1, ctx.measureText(label).width * fontRatio));
  ctx.font = `${px * fontRatio}px ${fontName}`;
  const w = Math.max(190, ctx.measureText(label).width + iconWidth + 100);
  const h = Math.max(138, px + 32);
  function rect(left: number, top: number, w: number, h: number, r: number, color: string) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(left, top, w, h, r);
    ctx.fill();
  }
  rect(-w / 2, -h / 2 + 8, w, h, 34, callout ? ink : accent);
  rect(-w / 2, -h / 2, w, h, 34, callout ? "#FFE580" : ink);
  const left = -w / 2 + 48;
  if (cue.kind === "trend") {
    for (let i = 0; i < 4; i++) {
      const bar = (24 + 18 * i) * clamp(progress * 2 - i / 3, 0.05, 1);
      rect(left + i * 22, 38 - bar, 15, bar, 6, accent);
    }
  } else if (cue.kind === "list") {
    for (let i = 0; i < 3; i++) {
      const row = i * 28 - 34;
      rect(left, row, 12, 12, 6, accent);
      rect(left + 24, row, (i === 2 ? 36 : 57) * clamp(progress * 2 - i / 2, 0.05, 1), 12, 6, accent);
    }
  }
  ctx.fillStyle = callout ? ink : counter ? accent : "#FFFFFF";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(counter ? counterText(label, progress) : label, iconWidth / 2, 0, w - iconWidth - 72);
  ctx.restore();
}

export function motionCaptionY(doc: EditDocument) {
  return doc.captions.enabled ? doc.captions.y + textTransform(doc, "captions").y : 0.8;
}
