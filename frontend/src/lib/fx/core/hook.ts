// The hook title of a Dynamic edits clip: the AI-written headline shown for the first seconds. Drawn here (browser and
// deno share this file) whenever the drawing stage runs; the ASS hook in media/captions.py remains only for the levels
// without it.
//
// Two styles, picked by the clip's caption template (HOOK_VARIANTS) so the title belongs to the captions under it:
//   stack    a white label that hugs every line (one silhouette, rounded where the lines differ in width), heavy dark
//            type and a marker box behind the numbers and power words;
//   outline  big type with a thick outline and a soft shadow straight on the picture, the numbers and power words in
//            the accent colour.
// Each template sets its own colours on top (MrBeast's yellow, Neon's glow ...); the font is
// the scene's. Both pop in and fade out.
//
// Layout: balanced lines (one for a short title, two preferred, three before the type shrinks), at most 0.88 W wide.
// Size: follows the title. A few words on one line grow up to 1.2 times the style's size, most titles take two lines,
// a long one shrinks before it takes a third.
// Placement: the top of the frame (top edge at 11 % of the height) on every clip. Only when the title would cover a
// head there does it move: right beneath that head, or without room there to the place that hides least of any face.
// Nothing else moves it but the studio's offset.
import type { DrawOp, Shadow } from "./host.ts";
import type { Rect } from "./constants.ts";
import { clamp, clamp01, easeOutCubic, keyframes, easeOutQuad } from "./easing.ts";
import { overlapArea, pathOp, pictureMatrix, placeAt, rectOp, round3, textOp, transformRect } from "./layout.ts";
import { registerGlobal } from "./registry.ts";
import type { PreparedScene } from "./scene.ts";
import { readsRightToLeft, trimAfterWord } from "./script.ts";
import { wordLefts } from "./spacing.ts";
import { rowCuts, type FxHookAnchor, type FxHookTitle } from "./types.ts";
import { pictureStateAt, type FxClock } from "./frame.ts";

/** How a title is drawn. Lengths in em of the title size unless stated. */
export interface HookVariant {
  style: "stack" | "outline";
  sizeU: number;             // px at a 1080 short side
  minSizeU: number;          // the floor three lines shrink to; only a single word wider than the frame goes below
  lineHeight: number;        // stack: the height of one line's label
  padX: number; padY: number;   // stack: the label around the text; outline: the room the outline and shadow take
  fill: string;              // stack: the label; outline: the type
  ink: string;               // stack: the type; outline: the outline
  strokeEm: number;          // outline: the outline's width
  /** Numbers and power words: a marker box behind them, or the accent as their colour. */
  key: "box" | "color";
  /** Accent used when the scene's is unreadable here (null: the default yellow). */
  accent: string | null;
  /** Ink of a key word on its marker box (stack: the type's own; outline: this). */
  keyInk: string;
  shadow: { dy: number; blur: number; color: string };   // em
  tiltDeg: number;           // added to the look's tilt
}

const STACK: HookVariant = {
  style: "stack", sizeU: 80, minSizeU: 58, lineHeight: 1.4, padX: 0.42, padY: 0, fill: "#FFFFFF", ink: "#0B0B0F",
  strokeEm: 0, key: "box", accent: null, keyInk: "#0B0B0F", shadow: { dy: 0.07, blur: 0.34, color: "rgba(0,0,0,0.32)" }, tiltDeg: 0,
};
const OUTLINE: HookVariant = {
  style: "outline", sizeU: 92, minSizeU: 64, lineHeight: 1.14, padX: 0.16, padY: 0.12, fill: "#FFFFFF", ink: "#000000",
  strokeEm: 0.1, key: "color", accent: null, keyInk: "#FFFFFF", shadow: { dy: 0.07, blur: 0.16, color: "rgba(0,0,0,0.6)" }, tiltDeg: 0,
};

/** The title style of each caption template; a template not listed here gets the stack. */
export const HOOK_VARIANTS: Readonly<Record<string, HookVariant>> = {
  // Clean captions: the label.
  tiktok: STACK, minimal: STACK, podcast: STACK, behind_head: STACK, emoji_drop: STACK, highlighter_swipe: STACK,
  stat_counter: STACK,
  // Stroked, loud captions: outlined type in the template's own colours.
  default: OUTLINE,
  marker_circle: OUTLINE,
  face_doodles: OUTLINE,
  slam: { ...OUTLINE, sizeU: 98, strokeEm: 0.11 },
  kinetic_stack: { ...OUTLINE, sizeU: 98, strokeEm: 0.11 },
  hormozi: { ...OUTLINE, key: "box", accent: "#00D95A" },
  mrbeast: { ...OUTLINE, fill: "#FFE600", accent: "#FF3B30", strokeEm: 0.12 },
  neon: { ...OUTLINE, fill: "#7DF9FF", ink: "#06123A", accent: "#FF4DFF", shadow: { dy: 0, blur: 0.5, color: "rgba(255,0,255,0.75)" } },
  decode_glitch: { ...OUTLINE, ink: "#050816", accent: "#00F0FF", shadow: { dy: 0.05, blur: 0.02, color: "rgba(255,0,170,0.9)" } },
};
/** The default style (tests). */
export const HOOK_STACK = STACK;
export const hookVariant = (template: string | null | undefined): HookVariant => HOOK_VARIANTS[template ?? ""] ?? STACK;

/** Shared geometry and motion, in em of the title size unless stated. */
export const HOOK = {
  lookSize: { subtle: 0.9, bold: 1, max: 1 },
  maxWidth: 0.88,            // of W, the whole title
  radius: 0.34,              // stack: corner radius
  snap: 0.5,                 // stack: neighbouring lines closer in half-width than this share one edge
  oneLine: 0.62,             // a title narrower than this share of the text width stays on one line
  twoLineFloor: 0.85,        // two lines may shrink to this share of the base size before a third line is used
  grow: 1.2,                 // the largest size, as a multiple of the base size (a short title)
  markPadX: 0.12, markHeight: 1.08, markRadius: 0.18,
  maxMarks: 2,
  mark: "#FFE45C",
  tiltDeg: { subtle: 0, bold: 0, max: -2 },
  inSeconds: 0.26, outSeconds: 0.2, fadeIn: 0.12,
  markDelay: 0.2, markSeconds: 0.18, markStagger: 0.08,
} as const;

/** Placement, as fractions of the frame height unless stated. */
export const HOOK_PLACE = {
  top: 0.11,                 // home: the title's top edge
  minFace: 0.05,             // faces smaller than this share of H are background people
  cover: 0.18,               // a head counts as covered when the title hides more than this share of its box
  share: 0.25,               // ... in at least this share of the window's face samples
  gap: 0.02,                 // between a chin and the title, and between the title and captions
  jump: 0.1,                 // the main head moving this far between two samples is a camera cut
  minShown: 2.2,             // a title that leaves at a camera cut still shows this long (s)
  beneathMax: 0.64,          // a title beneath a head ends no lower than this (classic captions start under it)
  // == media/caption_placement.py from here. Parts of a face, as height fractions of the detector's box (brow to chin).
  eyes: [0.28, 0.5], lower: [0.5, 0.92],
  feature: 0.3,              // covered too when this share of the eyes, or of the nose and mouth, is hidden
  onFace: 0.5,               // ... or this share of the title lies between brow and chin (a face larger than it)
  hair: 0.35,                // the hair above the box, as a share of its height
  head: 0.22,                // at home, a head whose hair and forehead are hidden this much is left too
  cost: { eyes: 1, lower: 0.8, face: 0.4, hair: 0.12, onFace: 0.5, away: 0.05, smaller: 0.06 },
  clearCost: 0.08,           // a place this cheap hides nothing that matters
  minGain: 0.1,              // the title leaves its home only for a place at least this much cheaper
  smaller: 0.8,              // the size it may shrink to for one
  bottomMax: 0.8,            // the platforms' own controls start under this
  step: 0.01,
} as const;

/** Superlatives, absolutes and hype words (== emoji_captions.POWER_WORDS). */
export const HOOK_POWER_WORDS: ReadonlySet<string> = new Set([
  "never", "always", "everything", "nothing", "everyone", "nobody", "anyone", "best", "worst", "most", "biggest",
  "huge", "massive", "tiny", "every", "only", "first", "last", "free", "now", "today", "instantly", "forever",
  "guaranteed", "proven", "secret", "truth", "fact", "literally", "actually", "exactly", "must", "need", "stop",
  "warning", "danger", "critical", "key", "important", "remember", "mistake", "wrong", "right", "perfect", "ultimate",
  "powerful", "insane", "crazy", "incredible", "amazing", "shocking", "viral", "million", "billion", "thousand",
  "percent", "double", "triple", "ten",
]);

const WIDE = /[⺀-鿿가-힯豈-﫿＀-￯\u{20000}-\u{2FA1F}]/u;
/** Closing punctuation that never starts a line. */
const NO_LINE_START = /^[、。，．！？：；）」』】〉》”’…,.!?:;)\]]/u;

export interface HookToken { text: string; glue: boolean }   // glue: a space before it (unless it starts a line)

/** Words split at spaces; text written without spaces (Han, kana, Hangul) breaks between characters. */
export function hookTokens(title: string): HookToken[] {
  const out: HookToken[] = [];
  for (const word of title.trim().split(/\s+/).filter(Boolean)) {
    let run = "", first = true;
    const flush = () => {
      if (!run) return;
      out.push({ text: run, glue: first && out.length > 0 });
      run = ""; first = false;
    };
    for (const ch of Array.from(word)) {
      if (!WIDE.test(ch)) { run += ch; continue; }
      if (NO_LINE_START.test(ch) && (run || !first)) {
        if (run) run += ch;
        else out[out.length - 1].text += ch;
        continue;
      }
      flush();
      out.push({ text: ch, glue: first && out.length > 0 });
      first = false;
    }
    flush();
  }
  return out;
}

const tokenKey = (text: string) => text.toLocaleLowerCase().replace(/[^\p{L}\p{N}%]+/gu, "");

/** Indices of the tokens that get a marker: numbers first, then power words, at most `HOOK.maxMarks`, in text order. */
export function hookMarks(tokens: readonly HookToken[]): number[] {
  const numbers: number[] = [], power: number[] = [];
  tokens.forEach((t, i) => {
    const key = tokenKey(t.text);
    if (/\p{N}/u.test(key)) numbers.push(i);
    else if (HOOK_POWER_WORDS.has(key)) power.push(i);
  });
  return [...numbers, ...power].slice(0, HOOK.maxMarks).sort((a, b) => a - b);
}

/** x from the card centre; mark: marker order (-1 none); mx, mw: the marked part (edge punctuation left out). */
export interface HookWord { text: string; x: number; w: number; mark: number; mx: number; mw: number }
/** y: line centre from the block centre; hw: half the width of the line's label (stack). */
export interface HookLine { words: HookWord[]; text: string; w: number; y: number; hw: number }
export interface HookLayout {
  text: string; family: string; px: number; lines: HookLine[];
  /** The card (output px, before tilt and motion). */
  w: number; h: number; cx: number; cy: number;
  start: number; end: number; tilt: number; look: FxHookTitle["look"]; mark: string; variant: HookVariant;
  /** Home at the top, beneath a head it would have covered, where it hides least of any face, or moved by hand. */
  slot: "top" | "beneath" | "clear" | "anchor";
  /** The automatic size: 1, or `HOOK_PLACE.smaller`. */
  size: number;
}

type Measure = (text: string) => number;

/** The partition of `widths` into `count` consecutive lines with the narrowest widest line (ties: the fuller last line). */
function balance(tokens: readonly HookToken[], widths: readonly number[], space: number, count: number): number[][] | null {
  const n = tokens.length;
  if (count > n) return null;
  const lineW = (a: number, b: number) => {   // tokens a..b-1
    let w = 0;
    for (let i = a; i < b; i++) w += widths[i] + (i > a && tokens[i].glue ? space : 0);
    return w;
  };
  let best: number[][] | null = null, bestWidest = Infinity, bestLast = -1;
  const walk = (from: number, left: number, lines: number[][], widest: number) => {
    if (widest > bestWidest) return;
    if (left === 1) {
      const w = lineW(from, n), all = Math.max(widest, w);
      if (all < bestWidest - 1e-6 || (Math.abs(all - bestWidest) <= 1e-6 && w > bestLast)) {
        best = [...lines, range(from, n)]; bestWidest = all; bestLast = w;
      }
      return;
    }
    for (let to = from + 1; to <= n - (left - 1); to++) walk(to, left - 1, [...lines, range(from, to)], Math.max(widest, lineW(from, to)));
  };
  walk(0, count, [], 0);
  return best;
}
const range = (a: number, b: number) => Array.from({ length: b - a }, (_, i) => a + i);

interface Block { px: number; lines: HookLine[]; w: number; h: number }

/** The title's lines and card size for a base size (no position). */
export function hookBlock(title: string, basePx: number, minPx: number, maxCardW: number, measure: (text: string, px: number) => number,
  v: HookVariant = STACK, maxPx = basePx): Block | null {
  const tokens = hookTokens(title);
  if (!tokens.length) return null;
  const marks = hookMarks(tokens);
  const at = (px: number, count: number) => {
    const m: Measure = (text) => measure(text, px);
    const widths = tokens.map((t) => m(t.text)), space = m(" ");
    const maxText = Math.max(1, maxCardW - 2 * v.padX * px);
    const lines = balance(tokens, widths, space, count);
    if (!lines) return null;
    const widest = Math.max(...lines.map((l) => l.reduce((s, i, k) => s + widths[i] + (k && tokens[i].glue ? space : 0), 0)));
    return { lines, widths, space, maxText, widest };
  };
  // Text width grows with the size, so the size at which `count` lines exactly fill the width follows from one layout.
  const fill = (count: number, share = 1) => {
    const f = at(basePx, count);
    return f ? (share * maxCardW) / (f.widest / basePx + 2 * share * v.padX) : 0;
  };
  // The size follows the title: a few words on one line grow up to maxPx, most titles take two lines (a little larger
  // when they are short, down to 85 % for a long one), and only then three lines, which shrink to the floor.
  let px: number, count: number;
  const one = at(basePx, 1)!;
  if (one.widest <= HOOK.oneLine * one.maxText) { count = 1; px = Math.min(maxPx, fill(1, HOOK.oneLine)); }
  else if (fill(2) >= HOOK.twoLineFloor * basePx) { count = 2; px = Math.min((basePx + maxPx) / 2, fill(2)); }
  else if (fill(3) > 0) { count = 3; px = Math.max(minPx, Math.min(basePx, fill(3))); }
  else { count = at(basePx, 2) ? 2 : 1; px = Math.max(minPx, Math.min(basePx, fill(count))); }
  px = Math.max(px, Math.min(basePx, minPx));
  let fit = at(px, count)!;
  // Still too wide (an unbreakable word): shrink as far as it takes.
  for (let pass = 0; pass < 5 && fit.widest > fit.maxText + 1e-6; pass++) {
    px = (px * fit.maxText) / fit.widest * 0.995;
    fit = at(px, count)!;
  }
  const lineH = v.lineHeight * px;
  const lines: HookLine[] = fit.lines.map((idx, li) => {
    const total = idx.reduce((s, i, k) => s + fit.widths[i] + (k && tokens[i].glue ? fit.space : 0), 0);
    // Whole words are placed in reading direction; the characters of a Han or kana word stay together, left to right.
    const whole: number[][] = [];
    idx.forEach((i, k) => { if (!k || tokens[i].glue) whole.push([i]); else whole[whole.length - 1].push(i); });
    const lefts = wordLefts(whole.map((w) => w.map((i) => tokens[i].text).join("")),
      whole.map((w) => w.reduce((s, i) => s + fit.widths[i], 0)), whole.map(() => fit.space), -total / 2);
    let x = 0, placed = 0;
    const words = idx.map((i, k): HookWord => {
      if (!k || tokens[i].glue) x = lefts[placed++];
      const word: HookWord = { text: tokens[i].text, x, w: fit.widths[i], mark: marks.indexOf(i), mx: x, mw: fit.widths[i] };
      if (word.mark >= 0) {
        // The marker sits behind the word itself, not its comma or quotes.
        const lead = /^[\p{P}\p{Z}]*(?=[\p{L}\p{N}$€£¥#])/u.exec(word.text)?.[0] ?? "";
        const core = trimAfterWord(word.text.slice(lead.length), "%");
        if (core && core !== word.text) {
          const leadW = lead ? measure(lead, px) : 0;
          word.mw = measure(core, px);
          word.mx = readsRightToLeft(word.text) ? x + word.w - leadW - word.mw : x + leadW;
        }
      }
      x += fit.widths[i];
      return word;
    });
    const text = idx.map((i, k) => (k && tokens[i].glue ? " " : "") + tokens[i].text).join("");
    return { words, text, w: total, y: (li - (count - 1) / 2) * lineH, hw: total / 2 + v.padX * px };
  });
  // Neighbouring labels of nearly the same width share one edge (a step shorter than a corner reads as a mistake).
  const snap = HOOK.snap * px;
  for (let pass = 0; pass < lines.length; pass++) {
    for (let i = 0; i + 1 < lines.length; i++) {
      if (lines[i].hw !== lines[i + 1].hw && Math.abs(lines[i].hw - lines[i + 1].hw) < snap) {
        lines[i].hw = lines[i + 1].hw = Math.max(lines[i].hw, lines[i + 1].hw);
      }
    }
  }
  const w = Math.min(maxCardW, Math.max(...lines.map((l) => l.w)) + 2 * v.padX * px);
  return { px, lines, w, h: count * lineH + 2 * v.padY * px };
}

// ----------------------------------------------------------------------------------------------- placement

/** A face row (normalised, output space) as a px box after the frame's picture transform; null for background people. */
function headRect(row: readonly number[], W: number, H: number, m: ReturnType<typeof pictureMatrix>): Rect | null {
  if (row.length < 4 || row[3] < HOOK_PLACE.minFace) return null;
  return transformRect(m, { x: row[0] * W, y: row[1] * H, w: row[2] * W, h: row[3] * H });
}

/** The heads on screen while the title shows: the boxes of every face sample, with its time. */
function headsDuring(p: PreparedScene, hook: FxHookTitle): { t: number; heads: Rect[] }[] {
  const W = p.width, H = p.height, out: { t: number; heads: Rect[] }[] = [];
  for (const [t, rows] of p.scene.face_track?.samples ?? []) {
    if (t < hook.start - 0.2 || t > hook.end + 0.2) continue;
    const e = clamp(t, hook.start, Math.max(hook.start, hook.end - 1e-3));
    const clock: FxClock = { e, o: e, frame: Math.round(e * 30) };
    const m = pictureMatrix(pictureStateAt(p, clock, p.faceAt(e)), W, H);
    out.push({ t: e, heads: (rows ?? []).map((row) => headRect(row, W, H, m)).filter((r): r is Rect => !!r) });
  }
  return out;
}

/** Camera cuts as the face track shows them: the largest head jumps, changes size, appears or goes. */
function headCuts(samples: readonly { t: number; heads: Rect[] }[], H: number): number[] {
  const main = (heads: Rect[]) => heads.reduce<Rect | null>((best, r) => (!best || r.h > best.h ? r : best), null);
  const cuts: number[] = [];
  for (let i = 1; i < samples.length; i++) {
    const a = main(samples[i - 1].heads), b = main(samples[i].heads);
    if (!a && !b) continue;
    const jump = !a || !b || Math.abs(a.y + a.h / 2 - b.y - b.h / 2) > HOOK_PLACE.jump * H
      || Math.abs(a.x + a.w / 2 - b.x - b.w / 2) > HOOK_PLACE.jump * H || Math.max(a.h, b.h) > 1.5 * Math.min(a.h, b.h);
    if (jump) cuts.push(samples[i].t);
  }
  return cuts;
}

type Band = [number, number];

/** The rows ([top, bottom] px) of the caption lines fx-core draws between `start` and `end`. */
function captionBands(p: PreparedScene, start: number, end: number): Band[] {
  const bands: Band[] = [];
  for (const chunk of p.chunks) {
    if (chunk.end <= start || chunk.start >= end || !chunk.words.length) continue;
    bands.push([
      Math.min(...chunk.words.map((w) => w.y)) - 0.15 * chunk.px,
      Math.max(...chunk.words.map((w) => w.y + w.h)) + 0.15 * chunk.px,
    ]);
  }
  return bands;
}

/** Share of `head`'s rows `from`..`to` (fractions of its height) hidden by `card`. */
const hiddenShare = (card: Rect, head: Rect, from = 0, to = 1): number => {
  const part: Rect = { x: head.x, y: head.y + from * head.h, w: head.w, h: (to - from) * head.h };
  return part.w > 0 && part.h > 0 ? overlapArea(card, part) / (part.w * part.h) : 0;
};
const [EYES_TOP, EYES_END] = HOOK_PLACE.eyes, [LOWER_TOP, LOWER_END] = HOOK_PLACE.lower;

/** Share of the title's height that lies between a face's brow and chin, times the share of its width reached. */
const onFace = (card: Rect, r: Rect): number => {
  const rows = Math.min(card.y + card.h, r.y + LOWER_END * r.h) - Math.max(card.y, r.y + EYES_TOP * r.h);
  return (Math.max(0, rows) / card.h) * Math.max(0, Math.min(card.x + card.w, r.x + r.w) - Math.max(card.x, r.x)) / r.w;
};

/** Whether a title there hides a face: a good share of it, its eyes, its mouth, or the middle of a large one. */
export const hidesFace = (card: Rect, head: Rect): boolean => hiddenShare(card, head) > HOOK_PLACE.cover
  || hiddenShare(card, head, EYES_TOP, EYES_END) > HOOK_PLACE.feature
  || hiddenShare(card, head, LOWER_TOP, LOWER_END) > HOOK_PLACE.feature
  || onFace(card, head) > HOOK_PLACE.onFace;

/** What a title there hides of the worst-off face (1: a pair of eyes). */
const faceCost = (card: Rect, heads: readonly Rect[]): number => Math.max(0, ...heads.map((r) => Math.max(
  HOOK_PLACE.cost.onFace * onFace(card, r),
  HOOK_PLACE.cost.eyes * hiddenShare(card, r, EYES_TOP, EYES_END)
  + HOOK_PLACE.cost.lower * hiddenShare(card, r, LOWER_TOP, LOWER_END)
  + HOOK_PLACE.cost.face * hiddenShare(card, r)
  + HOOK_PLACE.cost.hair * hiddenShare(card, r, -HOOK_PLACE.hair, 0))));

/**
 * Where a title goes: its home at the top (`HOOK_PLACE.top`) on every clip, and only when it would cover a head there
 * (for more than a moment), right beneath that head. Beneath needs room: clear of the captions fx-core draws, of other
 * heads, and no lower than `beneathMax`. When that only holds until a camera cut, the title is judged on its opening
 * shot and leaves at the cut (never before `minShown`). Without room it takes the place that hides least of any face
 * (hair and chest before eyes and mouth), also below the captions, or as `small` when that clears one; it stays at
 * home when nowhere is clearly better.
 *
 * A studio offset or scale saved without an anchor was made against the first placement rule, so that rule still places
 * it: only a face hidden for more than `cover` of its box moves the title, only to beneath it, else it stays at home.
 */
export function placeHook(p: PreparedScene, hook: FxHookTitle, block: Pick<Block, "w" | "h">, small?: Pick<Block, "w" | "h"> | null):
{ cy: number; slot: HookLayout["slot"]; end: number; small: boolean } {
  const W = p.width, H = p.height;
  const first = !hook.anchor && ((hook.x ?? 0) !== 0 || (hook.y ?? 0) !== 0 || (hook.scale ?? 1) !== 1);
  const hides = first ? (card: Rect, r: Rect) => hiddenShare(card, r) > HOOK_PLACE.cover : hidesFace;
  const home = HOOK_PLACE.top * H, x = (W - block.w) / 2;
  const at = (top: number): Rect => ({ x, y: top, w: block.w, h: block.h });
  const all = headsDuring(p, hook);
  const stay = { cy: home + block.h / 2, slot: "top" as const, end: hook.end, small: false };
  if (!all.length) return stay;
  /** The heads `card` covers until `end`, and whether that is more than a moment. */
  const covered = (card: Rect, end: number, hair = false) => {
    const samples = all.filter((s) => s.t < end);
    const hits = samples.map((s) => s.heads.filter((r) => hides(card, r)
      || (hair && !first && hiddenShare(card, r, -HOOK_PLACE.hair, 1) > HOOK_PLACE.head))).filter((heads) => heads.length);
    return { heads: hits.flat(), covers: samples.length > 0 && hits.length >= HOOK_PLACE.share * samples.length };
  };
  const cuts = [...rowCuts(p.scene.caption?.rows), ...headCuts(all, H)].sort((a, b) => b - a);
  const ends = [hook.end, ...cuts.filter((cut) => cut - hook.start >= HOOK_PLACE.minShown && cut < hook.end - 0.1)];
  // Fine at home but for a last shot that puts a face under it: it leaves at that cut.
  const last = ends.slice(1).reverse().find((cut) => {
    const shot = all.filter((s) => s.t >= cut);
    return shot.length >= 2 && shot.every((s) => s.heads.some((r) => hidesFace(at(home), r))) && !covered(at(home), cut).covers;
  });
  if (last !== undefined && !first) stay.end = last;
  if (!covered(at(home), hook.end, true).covers) return stay;
  const gap = HOOK_PLACE.gap * H;
  const avoid = (hook.avoid ?? []).map(([top, bottom]): Band => [top * H, bottom * H]);
  const clearOf = (bands: readonly Band[], top: number, h: number) => bands.every(([a, b]) => top >= b + gap || top + h <= a - gap);
  for (const end of ends) {
    const there = covered(at(home), end, true);
    if (!there.covers) continue;   // this shot alone would not have moved it
    // Under the lowest chin of the heads it would cover.
    const top = Math.max(...there.heads.map((r) => r.y + r.h)) + HOOK_PLACE.gap * H;
    const lowest = Math.min(HOOK_PLACE.beneathMax * H, ...captionBands(p, hook.start, end).map(([a]) => a - gap));
    const clear = top + block.h <= lowest && clearOf(avoid, top, block.h) && !covered(at(top), end).covers;
    if (clear) return { cy: top + block.h / 2, slot: "beneath", end, small: false };
  }

  if (first || !covered(at(home), hook.end).covers) return stay;   // only hair: not worth a smaller or a shorter title
  // Classic captions are the ASS layer's; without fx-core captions in the scene the title stays above their usual row.
  const bottom = (p.scene.caption ? HOOK_PLACE.bottomMax : HOOK_PLACE.beneathMax) * H;
  const cost = (b: Pick<Block, "w" | "h">, top: number, end: number) => {
    const card: Rect = { x: (W - b.w) / 2, y: top, w: b.w, h: b.h };
    const shown = all.filter((s) => s.t < end);
    if (!shown.length) return Infinity;
    return shown.reduce((sum, s) => sum + faceCost(card, s.heads), 0) / shown.length
      + HOOK_PLACE.cost.away * Math.abs(top - home) / H + (b === small ? HOOK_PLACE.cost.smaller : 0);
  };
  const best = (end: number) => {
    let found: { cost: number; top: number; b: Pick<Block, "w" | "h"> } | null = null;
    const taken = [...captionBands(p, hook.start, end), ...avoid];
    for (const b of small ? [block, small] : [block]) {
      for (let i = 0; home + i * HOOK_PLACE.step * H + b.h <= bottom + 1e-6; i++) {
        const top = home + i * HOOK_PLACE.step * H;
        if (!clearOf(taken, top, b.h)) continue;
        const c = cost(b, top, end);
        if (!found || c < found.cost - 1e-9) found = { cost: c, top, b };
      }
    }
    return found;
  };
  const placed = (spot: NonNullable<ReturnType<typeof best>>, end: number) =>
    ({ cy: spot.top + spot.b.h / 2, slot: "clear" as const, end, small: spot.b === small });
  const whole = best(hook.end), good = HOOK_PLACE.clearCost + HOOK_PLACE.cost.smaller;
  if (!whole || whole.cost > HOOK_PLACE.clearCost) {
    // Clear until a camera cut is better than half clear for the whole time.
    for (const end of ends.slice(1)) {
      if (cost(block, home, end) <= HOOK_PLACE.clearCost) return { ...stay, end };
      const shot = best(end);
      if (shot && shot.cost <= good && cost(block, home, end) - shot.cost >= HOOK_PLACE.minGain) return placed(shot, end);
    }
  }
  return whole && cost(block, home, hook.end) - whole.cost >= HOOK_PLACE.minGain ? placed(whole, hook.end) : stay;
}

// ----------------------------------------------------------------------------------------------- layout and drawing

const layouts = new WeakMap<PreparedScene, Map<string, HookLayout | null>>();

/** A readable marker colour: the hook's accent, unless it is too pale or too dark behind near-black type. */
export function hookMarkColor(accent: string | null | undefined): string {
  const m = /^#([0-9a-fA-F]{6})/.exec((accent ?? "").trim());
  if (!m) return HOOK.mark;
  const n = parseInt(m[1], 16), r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
  const luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  const chroma = (Math.max(r, g, b) - Math.min(r, g, b)) / 255;
  return luma < 0.45 || (luma > 0.9 && chroma < 0.25) ? HOOK.mark : `#${m[1].toUpperCase()}`;
}

/**
 * The laid-out, placed title of a prepared scene (null without one). `text` replaces the title while the studio's
 * field is being typed in. Memoised per scene and text.
 */
export function hookLayout(p: PreparedScene, text?: string): HookLayout | null {
  const hook = p.scene.hook;
  if (!hook) return null;
  const title = (text ?? hook.text).trim();
  let cache = layouts.get(p);
  if (!cache) { cache = new Map(); layouts.set(p, cache); }
  if (cache.has(title)) return cache.get(title)!;
  const u = p.u, W = p.width, H = p.height;
  const look = hook.look === "subtle" || hook.look === "max" ? hook.look : "bold";
  const scale = clamp(hook.scale ?? 1, 0.2, 4);
  const family = p.family(hook.font);
  const variant = hookVariant(hook.template);
  const blockAt = (size: number) => hookBlock(title, variant.sizeU * u * HOOK.lookSize[look] * size, variant.minSizeU * u * HOOK.lookSize[look] * size,
    HOOK.maxWidth * W, (t, px) => (p.measure(t, family, 100) * px) / 100, variant,
    variant.sizeU * u * HOOK.lookSize[look] * size * HOOK.grow);
  let block = blockAt(scale);
  let layout: HookLayout | null = null;
  if (block && hook.end > hook.start) {
    let placed: { cy: number; slot: HookLayout["slot"]; end: number };
    let size = 1;
    if (hook.anchor) {
      size = hook.anchor.scale;
      if (size !== 1) block = blockAt(scale * size) ?? block;
      const left = hook.anchor.end;
      placed = { cy: hook.anchor.top * H + block.h / 2, slot: "anchor",
        end: left !== undefined && left > hook.start ? Math.min(hook.end, left) : hook.end };
    } else {
      const small = blockAt(scale * HOOK_PLACE.smaller);
      const auto = placeHook(p, hook, block, small);
      if (auto.small && small) { block = small; size = HOOK_PLACE.smaller; }
      placed = auto;
    }
    layout = {
      text: title, family, px: block.px, lines: block.lines, w: block.w, h: block.h,
      cx: W * (0.5 + (hook.x ?? 0)), cy: placed.cy + H * (hook.y ?? 0),
      start: hook.start, end: placed.end, tilt: ((HOOK.tiltDeg[look] + variant.tiltDeg) * Math.PI) / 180, look,
      mark: hookKeyColor(hook.accent, variant), variant, slot: placed.slot, size,
    };
  }
  cache.set(title, layout);
  return layout;
}

/** What a studio offset made now starts from: the title stays exactly where, as large and as long as it is shown. */
export function hookAnchor(p: PreparedScene): FxHookAnchor | null {
  const l = hookLayout(p), hook = p.scene.hook;
  if (!l || !hook) return null;
  if (hook.anchor) return hook.anchor;
  return { top: clamp((l.cy - l.h / 2) / p.height - (hook.y ?? 0), 0, 1), scale: l.size, ...(l.end < hook.end ? { end: l.end } : {}) };
}

/** The card's box on screen (output px), for the studio's selection frame; null outside a title. */
export function hookBounds(p: PreparedScene, text?: string): Rect | null {
  const l = hookLayout(p, text);
  return l ? { x: l.cx - l.w / 2, y: l.cy - l.h / 2, w: l.w, h: l.h } : null;
}

/** Scale and opacity `local` seconds into a title shown for `dur`. */
export function hookMotion(look: HookLayout["look"], local: number, dur: number): { scale: number; alpha: number } {
  const inS = Math.min(HOOK.inSeconds, dur / 3), outS = Math.min(HOOK.outSeconds, dur / 3);
  const left = dur - local;
  if (left < outS) {
    const k = clamp01(left / outS);
    return { scale: 0.96 + 0.04 * k, alpha: k };
  }
  const alpha = clamp01(local / Math.min(HOOK.fadeIn, inS));
  const scale = look === "subtle"
    ? keyframes([{ t: 0, v: 0.94 }, { t: inS, v: 1, ease: easeOutCubic }], local)
    : keyframes([{ t: 0, v: 0.86 }, { t: inS * 0.62, v: 1.035, ease: easeOutCubic }, { t: inS, v: 1, ease: easeOutQuad }], local);
  return { scale, alpha };
}

/** The accent of a variant: the scene's when it reads there, else the variant's own, else the default yellow. */
export function hookKeyColor(accent: string | null | undefined, v: HookVariant): string {
  if (v.accent) return v.accent;
  return hookMarkColor(accent);
}

/** The outline of a stack of centred labels (half-widths `hw`, each `lineH` tall, top at `top`), corners rounded. */
export function stackOutline(hw: readonly number[], lineH: number, top: number, radius: number): number[] {
  const right: [number, number][] = [];
  hw.forEach((w, i) => {
    const y0 = top + i * lineH, y1 = y0 + lineH;
    if (i === 0 || hw[i - 1] !== w) right.push([w, y0]);
    if (i === hw.length - 1 || hw[i + 1] !== w) right.push([w, y1]);
  });
  const poly: [number, number][] = [...right, ...right.slice().reverse().map(([x, y]): [number, number] => [-x, y])];
  const n = poly.length, out: number[] = [];
  const len = (a: [number, number], b: [number, number]) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  for (let i = 0; i < n; i++) {
    const v = poly[i], prev = poly[(i + n - 1) % n], next = poly[(i + 1) % n];
    const dp = len(v, prev), dn = len(v, next);
    const r = Math.min(radius, dp / 2, dn / 2);
    const a: [number, number] = [v[0] + ((prev[0] - v[0]) / dp) * r, v[1] + ((prev[1] - v[1]) / dp) * r];
    const b: [number, number] = [v[0] + ((next[0] - v[0]) / dn) * r, v[1] + ((next[1] - v[1]) / dn) * r];
    // A quarter circle from a to b around the corner (the centre is opposite the vertex).
    const cx = a[0] + b[0] - v[0], cy = a[1] + b[1] - v[1];
    const a0 = Math.atan2(a[1] - cy, a[0] - cx);
    let sweep = Math.atan2(b[1] - cy, b[0] - cx) - a0;
    if (sweep > Math.PI) sweep -= 2 * Math.PI;
    if (sweep < -Math.PI) sweep += 2 * Math.PI;
    const steps = 8;
    for (let k = 0; k <= steps; k++) {
      const ang = a0 + (sweep * k) / steps;
      out.push(round3(cx + r * Math.cos(ang)), round3(cy + r * Math.sin(ang)));
    }
  }
  return out;
}

/** The title's ops at edit time `t` ([] outside its window). */
export function hookOps(p: PreparedScene, t: number, text?: string): DrawOp[] {
  const l = hookLayout(p, text);
  if (!l || t < l.start || t >= l.end) return [];
  const v = l.variant, local = t - l.start, dur = l.end - l.start;
  const { scale, alpha } = hookMotion(l.look, local, dur);
  if (alpha <= 0) return [];
  const transform = placeAt(round3(l.cx), round3(l.cy), l.tilt, scale);
  const lineH = v.lineHeight * l.px;
  const shadow: Shadow = { color: v.shadow.color, blur: v.shadow.blur * l.px, dx: 0, dy: v.shadow.dy * l.px };
  const ops: DrawOp[] = [];
  if (v.style === "stack") {
    const top = l.lines[0].y - lineH / 2;
    ops.push(pathOp({
      points: stackOutline(l.lines.map((line) => line.hw), lineH, top, HOOK.radius * l.px), closed: true, fill: v.fill,
      stroke: null, strokePx: 0, transform, alpha, shadow,
    }));
  }
  const inS = Math.min(HOOK.inSeconds, dur / 3);
  const markStart = Math.min(HOOK.markDelay, inS * 0.77);
  const boxed = new Set<HookWord>();
  if (v.key === "box") {
    for (const line of l.lines) {
      for (const w of line.words) {
        if (w.mark < 0) continue;
        const k = easeOutCubic(clamp01((local - markStart - w.mark * HOOK.markStagger) / HOOK.markSeconds));
        if (k <= 0) continue;
        boxed.add(w);
        const h = HOOK.markHeight * l.px, pad = HOOK.markPadX * l.px;
        ops.push(rectOp({
          x: w.mx - pad, y: line.y - h / 2, w: (w.mw + 2 * pad) * k, h, radius: HOOK.markRadius * l.px, fill: l.mark, transform, alpha,
          ...(v.style === "outline" ? { shadow } : {}),
        }));
      }
    }
  }
  const words = l.lines.flatMap((line) => line.words.map((w) => ({ w, y: line.y })));
  if (v.style === "outline") {
    // Every outline first, then every fill: a neighbour's outline never crosses a letter.
    const strokePx = v.strokeEm * l.px;
    for (const { w, y } of words) {
      if (boxed.has(w)) continue;
      ops.push(textOp({ text: w.text, font: l.family, px: l.px, x: w.x, y, align: "left", fill: null, stroke: v.ink, strokePx, join: "round", shadow, transform, alpha }));
    }
    for (const { w, y } of words) {
      const fill = boxed.has(w) ? v.keyInk : w.mark >= 0 && v.key === "color" ? l.mark : v.fill;
      ops.push(textOp({ text: w.text, font: l.family, px: l.px, x: w.x, y, align: "left", fill, transform, alpha }));
    }
    return ops;
  }
  for (const { w, y } of words) {
    ops.push(textOp({ text: w.text, font: l.family, px: l.px, x: w.x, y, align: "left", fill: v.ink, transform, alpha }));
  }
  return ops;
}

registerGlobal({
  id: "hook",
  layer: "hook",
  active: (p, clock) => !!p.scene.hook && !p.hookDetached && clock.e >= p.scene.hook.start && clock.e < p.scene.hook.end,
  ops: (dc) => hookOps(dc.scene, dc.t),
});
