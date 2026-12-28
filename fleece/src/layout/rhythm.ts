import type { FaceSample, FocusKey, Framing, Shot } from "../types.ts";
import { clampKey, focusAt, type Size } from "./crop.ts";

/**
 * One camera angle, cut like three. An editor with a single picture of somebody talking changes its size every few
 * seconds, on the word that starts a thought, and goes close when it counts. Each size is held, creeps in a little,
 * and the change is a hard cut: a zoom that travels looks like an effect.
 */

/** A word on the finished video, and whether it is one the clip turns on. */
export interface Beat { text: string; start: number; end: number; strong: boolean }

export interface RhythmInput {
  /** The crop as it would be without any of this, in output seconds. */
  focus: FocusKey[];
  /** Everything below is in output seconds, too. */
  shots: Shot[];
  beats: Beat[];
  /** Faces as fractions of the source. */
  faces: FaceSample[];
  /** Where speech was cut out. The picture jumps there, and another size makes the jump a cut. */
  jumps: number[];
  /** Stretches in which the footage is several pictures in one frame. */
  panels: { start: number; end: number; face?: { x: number; y: number; w: number; h: number } | undefined; still?: boolean | undefined }[];
  crop: Size;
  fps: number;
  energy: NonNullable<Framing["energy"]>;
}

/** Seconds a size is held: never shorter, best, and what counts as long. And how much closer the middle and the close size are. */
const PACE = {
  calm: { least: 2.6, best: 4.6, middle: 1.12, close: 1.26 },
  bold: { least: 1.3, best: 2.7, middle: 1.2, close: 1.42 },
  max: { least: 0.9, best: 1.9, middle: 1.24, close: 1.52 },
} as const;
/** A face this high fills a phone. Closer than that is a mistake, and so is a cut that hardly changes the size. */
const FILLS = 0.44, NOTICED = 1.09;
/** How much a held size creeps in per second, and at most. */
const CREEP = 0.011, CREPT = 0.045;
/** Where the middle of the face belongs in a closer picture, from the top. */
const EYELINE = 0.42;
/** No cut this close to one that is already in the footage. */
const CLEAR = 0.8;
/** A layout that changes this close to a cut changes with it. */
const EDGE = 0.2;
/** The other people in a picture count when their faces are at least this large next to the main one. */
const ALSO = 0.45;

const median = (values: number[]): number => values.toSorted((a, b) => a - b)[values.length >> 1]!;

interface Person { x: number; y: number; /** Height as a share of the widest crop. */ size: number; /** The closest zoom that still shows everybody. */ limit: number }

/** Whom this stretch shows. Undefined when nobody is there most of the time: then there is nothing to go closer to. */
function whom(samples: FaceSample[], focus: FocusKey[], crop: Size): Person | undefined {
  const seen = samples.flatMap(({ t, faces }) => {
    const { x, y, zoom } = focusAt(focus, t);
    const inside = faces.filter((f) => Math.abs(f.x + f.w / 2 - x) < crop.w / zoom / 2 && Math.abs(f.y + f.h / 2 - y) < crop.h / zoom / 2);
    if (inside.length === 0) return [];
    const main = inside.reduce((a, b) => (b.w * b.h > a.w * a.h ? b : a));
    const all = inside.filter((f) => f.h >= main.h * ALSO);
    const [left, right] = [Math.min(...all.map((f) => f.x)), Math.max(...all.map((f) => f.x + f.w))];
    const [top, bottom] = [Math.min(...all.map((f) => f.y)), Math.max(...all.map((f) => f.y + f.h))];
    return [{ x: (left + right) / 2, y: (top + bottom) / 2, size: main.h / crop.h, limit: Math.min(crop.w / ((right - left) * 1.35), crop.h / ((bottom - top) * 1.7)) }];
  });
  if (seen.length < Math.max(1, samples.length * 0.6)) return undefined;
  return { x: median(seen.map((s) => s.x)), y: median(seen.map((s) => s.y)), size: median(seen.map((s) => s.size)), limit: seen.map((s) => s.limit).toSorted((a, b) => a - b)[Math.floor(seen.length * 0.1)]! };
}

/** Moments a cut would feel meant, and how much. */
function candidates({ beats, jumps, fps }: RhythmInput): { t: number; worth: number; strong: boolean }[] {
  const early = (t: number): number => Math.max(0, Math.round(t * fps) - 1) / fps;
  const spoken = beats.map((beat, i) => {
    const before = beats[i - 1], pause = before ? beat.start - before.end : 1;
    const starts = !before || /[.!?…。！？]["'”’)\]]*$/u.test(before.text) ? 1 : /[,;:،、，；：]["'”’)\]]*$/u.test(before.text) || pause > 0.22 ? 0.45 : -0.35;
    return { t: early(beat.start), worth: starts + (beat.strong ? 0.9 : 0), strong: beat.strong };
  });
  // A jump shows on its very frame, so that is where the size changes.
  return [...spoken.filter((s) => !jumps.some((j) => Math.abs(j - s.t) < 0.25)), ...jumps.map((t) => ({ t: Math.round(t * fps) / fps, worth: 2.2, strong: beats.some((b) => b.strong && Math.abs(b.start - t) < 0.4) }))]
    .sort((a, b) => a.t - b.t);
}

/** The cuts between two moments that are worth most, for the pace asked for. */
function chooseCuts(from: number, to: number, all: ReturnType<typeof candidates>, { least, best }: { least: number; best: number }): ReturnType<typeof candidates> {
  const points = [{ t: from, worth: 0, strong: false }, ...all.filter((c) => c.t >= from + CLEAR && c.t <= to - CLEAR), { t: to, worth: 0, strong: false }];
  const held = (length: number, last: boolean): number => (length < least && !last ? -Infinity : -2.2 * (Math.log(length / best) ** 2) * (length > best ? 1.3 : 0.7));
  const scores: { value: number; from: number }[] = [{ value: 0, from: -1 }];
  for (let i = 1; i < points.length; i++) {
    let choice = { value: -Infinity, from: 0 };
    for (let j = 0; j < i; j++) {
      const value = scores[j]!.value + held(points[i]!.t - points[j]!.t, i === points.length - 1) + points[i]!.worth;
      if (value > choice.value) choice = { value, from: j };
    }
    scores.push(choice);
  }
  const chosen: typeof points = [];
  for (let i = scores.at(-1)!.from; i > 0; i = scores[i]!.from) chosen.unshift(points[i]!);
  return chosen;
}

/** Seconds between two full-size faces out of a small panel, how much longer to wait for a strong word, and how long one stays. */
/** This share of a face may be outside its camera. */
const LEANS = 0.12;
/** Of the frame's width: a face larger than that at full size loses an eye or an ear. */
const WIDEST = 0.75;
const FACE = { apart: 6, patience: 3, least: 0.9, most: 2.2, after: 1.2 };

/** In a stack of several pictures only one thing is worth a cut: the face that reacts, alone and as large as it gets. */
function reactions(panel: RhythmInput["panels"][number], { beats, faces, crop, fps }: RhythmInput): { from: number; to: number; key: Omit<FocusKey, "t"> }[] {
  const box = panel.face;
  if (!box || panel.still) return [];
  const zoom = Math.min(crop.w / box.w, crop.h / box.h, 3.2) >= 1 ? Math.min(3.2, Math.max(crop.w / box.w, crop.h / box.h)) : 1;
  if (zoom < 1.2) return [];
  const found: { from: number; to: number; key: Omit<FocusKey, "t"> }[] = [];
  let free = panel.start + FACE.after;
  beats.forEach((beat, i) => {
    // Nothing strong for long? Then what they say next is reason enough to look at them.
    const opens = i === 0 || /[.!?…。！？]["'”’)\]]*$/u.test(beats[i - 1]!.text) || beat.start - beats[i - 1]!.end > 0.6;
    if (beat.start < free || !(beat.strong || (opens && beat.start > free + FACE.patience))) return;
    // To the end of what is being said, as long as that is not far.
    let last = i;
    while (beats[last + 1] && beats[last + 1]!.end - beat.start <= FACE.most && beats[last + 1]!.start - beats[last]!.end < 0.4) last++;
    const from = Math.max(0, Math.round(beat.start * fps) - 1) / fps;
    const to = Math.round(Math.min(panel.end, Math.max(from + FACE.least, beats[last]!.end + 0.15)) * fps) / fps;
    const during = faces.filter((s) => s.t >= from && s.t < to).flatMap((s) => s.faces.filter((f) => f.x + f.w / 2 > box.x && f.x + f.w / 2 < box.x + box.w && f.y + f.h / 2 > box.y && f.y + f.h / 2 < box.y + box.h));
    // Somebody who leans out of their camera would fill the screen with a cap: the detector still guesses the chin, below the panel.
    const cutOff = during.length > 0 && median(during.map((f) => Math.max(f.y + f.h - box.y - box.h, box.y - f.y) / f.h)) > LEANS;
    if (cutOff) return;
    if (to - from < FACE.least || to > panel.end || during.length === 0) return;
    if (median(during.map((f) => f.w)) * zoom > WIDEST * crop.w) return;
    const half = { w: crop.w / zoom / 2, h: crop.h / zoom / 2 };
    const within = (value: number, low: number, high: number): number => (low > high ? (low + high) / 2 : Math.min(high, Math.max(low, value)));
    found.push({ from, to, key: {
      x: within(median(during.map((f) => f.x + f.w / 2)), box.x + half.w, box.x + box.w - half.w),
      y: within(median(during.map((f) => f.y + f.h / 2)), box.y + half.h, box.y + box.h - half.h), zoom,
    } });
    free = to + FACE.apart;
  });
  return found;
}

/** The shots, cut also where the layout changes: that need not look like a cut when the speaker stays where they were. */
function atPanels(shots: RhythmInput["shots"], panels: RhythmInput["panels"]): RhythmInput["shots"] {
  const edges = panels.flatMap((p) => [p.start, p.end]).toSorted((a, b) => a - b);
  return shots.flatMap((shot) => {
    const inside = edges.filter((t, i) => t > shot.start + EDGE && t < shot.end - EDGE && (i === 0 || t - edges[i - 1]! > EDGE));
    const at = [shot.start, ...inside, shot.end];
    return at.slice(1).map((end, i) => ({ ...shot, start: at[i]!, end }));
  });
}

/** The crop with cuts between sizes in it. Shots without a person, and stretches of several pictures, keep the crop they had. */
export function cutSizes(input: RhythmInput): FocusKey[] {
  const { focus, faces, crop, fps, panels } = input, pace = PACE[input.energy], shots = atPanels(input.shots, panels);
  const all = candidates(input), keys: FocusKey[] = [];
  /** The old crop between two moments, cut at both ends. */
  const asBefore = (start: number, end: number): void => {
    keys.push({ ...focusAt(focus, start), t: start, ease: "cut" }, ...focus.filter((k) => k.t > start + 1e-6 && k.t < end - 1e-6));
    const next = focus.find((k) => k.t >= end - 1e-6);
    if (next?.ease === "smooth") keys.push({ ...focusAt(focus, end - 1 / fps), t: end - 1 / fps, ease: "smooth" });
  };

  let wide = true;
  for (const shot of shots) {
    const panel = panels.find((p) => Math.min(p.end, shot.end) - Math.max(p.start, shot.start) > (shot.end - shot.start) / 2);
    if (panel) {
      let at = shot.start;
      for (const { from, to, key } of reactions({ ...panel, start: Math.max(panel.start, shot.start), end: Math.min(panel.end, shot.end) }, input)) {
        if (from > at) asBefore(at, from);
        keys.push({ ...key, t: from, ease: "cut" }, { ...key, zoom: key.zoom! * (1 + CREEP * 2 * (to - from)), t: to - 1 / fps, ease: "smooth" });
        at = to;
      }
      if (shot.end - at > 0.5 / fps) asBefore(at, shot.end);
      wide = true;
      continue;
    }

    const person = whom(faces.filter((s) => s.t >= shot.start && s.t < shot.end), focus, crop);
    const most = person ? Math.min(person.limit, FILLS / person.size, pace.close) : 1;
    const cuts = most >= NOTICED ? chooseCuts(shot.start, shot.end, all, pace) : [];
    if (!person || most < NOTICED || (cuts.length === 0 && wide)) {
      asBefore(shot.start, shot.end);
      wide = !wide || !person;
      continue;
    }
    const middle = Math.min(pace.middle, 1 + (most - 1) * 0.55);
    const edges = [{ t: shot.start, strong: false }, ...cuts, { t: shot.end, strong: false }];
    let size = 1, before = 1;
    edges.slice(0, -1).forEach(({ t: start, strong }, i) => {
      const end = edges[i + 1]!.t;
      // The closest size is kept for the word that needs it, not used up right before.
      const save = edges[i + 1]!.strong;
      const next = i === 0 ? (wide ? 1 : middle) : strong && size < most ? most : size > 1 ? (size === middle && before === 1 && !save && most / middle >= NOTICED ? most : 1) : middle >= NOTICED ? middle : most;
      [before, size] = [size, next];
      const grown = Math.min(CREPT, CREEP * (end - start));
      const near = faces.filter((s) => s.t >= start && s.t < end), who = whom(near, focus, crop) ?? person;
      const look = (t: number, zoom: number, ease: "cut" | "smooth"): FocusKey => {
        // The widest size is the crop as it was. The closer it gets, the more the face decides.
        const old = focusAt(focus, t), weight = Math.min(1, (size - 1) / 0.12);
        return clampKey({ t, ease, zoom, x: old.x + (who.x - old.x) * weight, y: old.y + (who.y + ((0.5 - EYELINE) * crop.h) / zoom - old.y) * weight }, crop);
      };
      keys.push(look(start, size, "cut"));
      if (end - start > 0.5) keys.push(look(end - 1 / fps, size * (1 + grown), "smooth"));
    });
    wide = size > 1;
  }
  return keys;
}
