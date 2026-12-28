import type { ClipLayout, FaceSample, FocusKey, Rect, Shot, Subject } from "../types.ts";
import { clampKey, focusAt, widestCrop, type Size } from "./crop.ts";
import { apart } from "./subject.ts";

type Face = FaceSample["faces"][number];
/** Faces much smaller than the main one are bystanders. */
const BYSTANDER = 0.25;
/** The eyes sit a little above the middle of the picture. */
const HEADROOM = 0.08;

const area = (f: Rect): number => f.w * f.h;
const middle = (f: Rect): number => f.x + f.w / 2;
const median = (values: number[]): number => {
  const sorted = values.toSorted((a, b) => a - b), half = sorted.length >> 1;
  return sorted.length % 2 ? sorted[half]! : (sorted[half - 1]! + sorted[half]!) / 2;
};
const average = (values: number[]): number => values.reduce((a, b) => a + b, 0) / values.length;
/** Middle of the group, not of its members, so that both faces of a pair get the same room. */
const groupMiddle = (faces: Rect[]): number => (Math.min(...faces.map((f) => f.x)) + Math.max(...faces.map((f) => f.x + f.w))) / 2;

/** Whether a crop centred on x shows the face with some room beside it. At the edge of the source there is no more room to give. */
function shows(x: number, width: number, face: Rect): boolean {
  const off = middle(face) - x;
  const atEdge = off < 0 ? x - width / 2 < 1e-6 : x + width / 2 > 1 - 1e-6;
  return Math.abs(off) <= (atEdge ? width / 2 : Math.max(width / 2 - face.w * 0.6, width * 0.1));
}

const mainFaces = (samples: FaceSample[]): FaceSample[] => {
  const seen = samples.filter((s) => s.faces.length > 0);
  if (seen.length === 0 || seen.length < samples.length * 0.25) return [];
  const usual = median(seen.map((s) => Math.max(...s.faces.map(area))));
  return seen.map((s) => ({ t: s.t, faces: s.faces.filter((f) => area(f) >= usual * BYSTANDER) })).filter((s) => s.faces.length > 0);
};

/** A face cut by the edge of the picture looks like a mistake, whoever it is. */
function cuts(x: number, width: number, f: Rect): boolean {
  const inside = (Math.min(x + width / 2, f.x + f.w) - Math.max(x - width / 2, f.x)) / f.w;
  return inside > 0.1 && inside < 0.9;
}

/** How much of the faces in a picture is cut in half: 1 for one main face. */
const halved = (x: number, width: number, faces: Face[], usual: number): number =>
  faces.reduce((sum, f) => sum + (cuts(x, width, f) ? Math.min(1, area(f) / usual) : 0), 0);

/** How good a crop centred on x is at one moment: faces in view count for it, faces cut in half against it. */
function worth(x: number, width: number, faces: Face[], usual: number): number {
  const seen = faces.filter((f) => shows(x, width, f));
  const value = seen.reduce((sum, f) => sum + Math.min(1, area(f) / usual), 0) - 0.6 * halved(x, width, faces.filter((f) => !seen.includes(f)), usual);
  return seen.length === 0 ? value : value - (0.3 * Math.abs(groupMiddle(seen) - x)) / width;
}

function bestPlace(width: number, score: (x: number) => number): number {
  let best = { x: 0.5, score: -Infinity };
  for (let i = 0; i <= 80; i++) {
    const x = width / 2 + ((1 - width) * i) / 80, value = score(x);
    if (value > best.score + 1e-9) best = { x, score: value };
  }
  return best.x;
}

/** The longest time, in seconds, for which something is wrong with a crop. */
function longest<T extends { t: number }>(samples: T[], wrong: (sample: T) => boolean): number {
  let since = Infinity, most = 0;
  for (const s of samples) {
    since = wrong(s) ? Math.min(since, s.t) : Infinity;
    most = Math.max(most, s.t - since);
  }
  return most;
}
/** Nobody in view, or half a face at the edge, for longer than this is a mistake people see. */
const GLIMPSE = 0.3;

/** The still crop that shows the most face over the whole shot. It `holds` when somebody is in view all the time. */
function bestStill(samples: FaceSample[], width: number, usual: number): { x: number; faces: Face[]; holds: boolean } {
  const score = (x: number): number => average(samples.map((s) => worth(x, width, s.faces, usual)));
  const shown = (x: number): Face[][] => samples.map((s) => s.faces.filter((f) => shows(x, width, f))).filter((f) => f.length > 0);
  let x = bestPlace(width, score), target = x;
  if (shown(x).length === 0) return { x: 0.5, faces: [], holds: false };
  // In the middle of the faces, unless that would cut somebody beside them.
  const group = median(shown(x).map(groupMiddle)), centred = Math.min(1 - width / 2, Math.max(width / 2, group));
  if (score(centred) >= score(x) - 0.05) [x, target] = [centred, group];
  const nobody = (s: FaceSample): boolean => !s.faces.some((f) => shows(x, width, f));
  return { x: target, faces: shown(x).flat(), holds: shown(x).length >= samples.length * 0.85 && longest(samples, nobody) <= GLIMPSE };
}

/** Detection trembles; a head does not. */
const steady = (points: { t: number; x: number }[]): { t: number; x: number }[] =>
  points.map(({ t }) => ({ t, x: average(points.filter((p) => Math.abs(p.t - t) <= 0.35).map((p) => p.x)) }));

/** Follows one face through the shot: the same id if there is one, otherwise the nearest face. */
function path(samples: FaceSample[]): { t: number; x: number }[] {
  let last: Face | undefined;
  return steady(samples.map(({ t, faces }) => {
    const biggest = faces.reduce((a, b) => (area(b) > area(a) ? b : a));
    const near = last && (faces.find((f) => f.id !== undefined && f.id === last!.id)
      ?? faces.filter((f) => Math.abs(middle(f) - middle(last!)) < 0.2).sort((a, b) => Math.abs(middle(a) - middle(last!)) - Math.abs(middle(b) - middle(last!)))[0]);
    last = near ?? biggest;
    return { t, x: middle(last) };
  }));
}

/** As few keys as possible that stay within `slack` of the path. */
function follow(points: { t: number; x: number }[], slack: number): { t: number; x: number }[] {
  let keep = [0, points.length - 1];
  for (;;) {
    const keys = keep.map((i): FocusKey => ({ ...points[i]!, y: 0 }));
    let worst = { index: -1, off: slack };
    points.forEach((p, index) => {
      const off = Math.abs(focusAt(keys, p.t).x - p.x);
      if (off > worst.off && !keep.includes(index)) worst = { index, off };
    });
    if (worst.index < 0) return keep.map((i) => points[i]!);
    keep = [...keep, worst.index].sort((a, b) => a - b);
  }
}

/**
 * Keys for one shot (source seconds), pointing at the faces even where the crop cannot go: still if a still crop keeps the
 * faces in view and whole, moving with them if not.
 */
export function followFaces(samples: FaceSample[], shot: Shot, crop: Size): FocusKey[] {
  const centre: FocusKey = { t: shot.start, x: 0.5, y: 0.5, zoom: 1, ease: "cut" };
  const seen = mainFaces(samples);
  if (seen.length === 0) return [centre];
  const usual = median(seen.map((s) => Math.max(...s.faces.map(area))));
  const still = bestStill(seen, crop.w, usual);
  const y = median((still.faces.length > 0 ? still.faces : seen.flatMap((s) => s.faces)).map((f) => f.y + f.h / 2)) + HEADROOM * crop.h;
  const resting = [{ ...centre, x: still.x, y }];
  if (seen.length < 3) return resting;

  const move = (points: { t: number; x: number }[], slack: number): FocusKey[] =>
    follow(points.map((p) => ({ t: p.t, x: clampKey({ ...centre, x: p.x }, crop).x })), crop.w * slack)
      .map((p, i) => clampKey({ t: i === 0 ? shot.start : p.t, x: p.x, y, zoom: 1, ease: i === 0 ? "cut" : "smooth" }, crop));
  if (!still.holds) return move(path(seen), 0.12);

  // People drift past the edge of a crop that stands still. Drifting along is worth it only if that keeps every face whole.
  const cutFor = (keys: FocusKey[]): number => longest(seen, (s) => s.faces.some((f) => cuts(focusAt(keys, s.t).x, crop.w, f)));
  if (cutFor(resting) <= GLIMPSE) return resting;
  const drift = move(steady(seen.map((s) => ({ t: s.t, x: bestPlace(crop.w, (x) => worth(x, crop.w, s.faces, usual) - (0.5 * Math.abs(x - still.x)) / crop.w) }))), 0.05);
  const gentle = drift.every((k, i) => i === 0 || Math.abs(k.x - drift[i - 1]!.x) <= 0.4 * crop.w * (k.t - drift[i - 1]!.t));
  return gentle && cutFor(drift) <= GLIMPSE ? drift : resting;
}

/** Less of the subject than this in view is a mistake. */
const COVERED = 0.9;
/** Room beside the subject, as a share of the crop. */
const AIR = 0.06;

/**
 * Keys for a shot whose subject is known. It belongs in the middle; faces beside it only push the crop aside when it would
 * cut one of them in half. When the shot moves on to something that is too far away to show
 * together with what came before, the picture cuts there: gliding across would show neither of them for a while.
 */
function followSubject(subjects: Subject[], samples: FaceSample[], shot: Shot, crop: Size): FocusKey[] {
  const shown = (x: number, s: Rect): number => {
    const from = Math.max(0, s.x - AIR * crop.w), to = Math.min(1, s.x + s.w + AIR * crop.w);
    return Math.max(0, Math.min(x + crop.w / 2, to) - Math.max(x - crop.w / 2, from)) / Math.min(to - from, crop.w);
  };
  const faces = mainFaces(samples), usual = median(faces.map((s) => Math.max(...s.faces.map(area))).concat(faces.length === 0 ? [1] : []));
  const near = new Map(faces.map((s) => [s.t, s.faces]));
  const score = (x: number, s: Subject): number => 3 * shown(x, s) - halved(x, crop.w, near.get(s.t) ?? [], usual) - (0.3 * Math.abs(middle(s) - x)) / crop.w;
  const key = (t: number, x: number, y: number, ease: "cut" | "smooth"): FocusKey => clampKey({ t, x, y, zoom: 1, ease }, crop);
  /** One still crop, if it keeps the subject in view all the time. */
  const still = (part: Subject[]): number | undefined => {
    const x = bestPlace(crop.w, (at) => average(part.map((s) => score(at, s))));
    return longest(part, (s) => shown(x, s) < COVERED) <= GLIMPSE ? x : undefined;
  };
  const height = (part: Subject[]): number => median(part.map((s) => s.y + s.h / 2));

  const all = still(subjects);
  if (all !== undefined) return [key(shot.start, all, height(subjects), "cut")];
  const parts: Subject[][] = [];
  for (const s of subjects) {
    const last = parts.at(-1)?.at(-1);
    if (last && !apart(last, s)) parts.at(-1)!.push(s);
    else parts.push([s]);
  }
  return parts.flatMap((part, n) => {
    const start = n === 0 ? shot.start : part[0]!.t, x = still(part), y = height(part);
    if (x !== undefined) return [key(start, x, y, "cut")];
    const path = steady(part.map((s) => ({ t: s.t, x: bestPlace(crop.w, (at) => score(at, s)) })));
    return follow(path, 0.05 * crop.w).map((p, i) => (i === 0 ? key(start, p.x, y, "cut") : key(p.t, p.x, y, "smooth")));
  });
}

/** Two still crops for a split screen: the left person on top. Undefined when there are no two people apart. */
export function splitFaces(samples: FaceSample[], shot: Shot, crop: Size): [FocusKey, FocusKey] | undefined {
  const faces = mainFaces(samples).flatMap((s) => s.faces);
  if (faces.length === 0) return undefined;
  const first = faces.reduce((a, b) => (area(b) > area(a) ? b : a));
  const beside = (f: Face) => Math.abs(middle(f) - middle(first)) > Math.max(f.w, first.w) * 1.1;
  const others = faces.filter(beside);
  if (others.length < faces.length * 0.15) return undefined;
  const second = others.reduce((a, b) => (area(b) > area(a) ? b : a));
  const person = (one: Face): FocusKey => {
    const group = faces.filter((f) => Math.abs(middle(f) - middle(one)) < one.w);
    const height = median(group.map((f) => f.h));
    const zoom = Math.min(2, Math.max(1, (0.36 * crop.h) / height));
    return clampKey({ t: shot.start, x: median(group.map(middle)), y: median(group.map((f) => f.y + f.h / 2)) + (HEADROOM * crop.h) / zoom, zoom, ease: "cut" }, crop);
  };
  return [person(first), person(second)].sort((a, b) => a.x - b.x) as [FocusKey, FocusKey];
}

export interface FocusInput {
  clip: { from: number; to: number; speed: number; start: number; end: number };
  layout: ClipLayout;
  focus: "auto" | FocusKey[];
  focus2?: FocusKey[];
  push: number;
  source: Size;
  frame: Size;
  faces: FaceSample[];
  /** From trackSubjects. */
  subjects?: Subject[];
  shots: Shot[];
  fps: number;
}

/** Shots of the source that a clip shows. Pieces shorter than two frames join their neighbour. */
function shotsOf({ clip, shots, fps }: FocusInput): Shot[] {
  const least = (2 * clip.speed) / fps;
  const edges = [clip.from];
  for (const t of shots.flatMap((s) => [s.start, s.end]).sort((a, b) => a - b)) {
    if (t - edges.at(-1)! >= least && clip.to - t >= least) edges.push(t);
  }
  return edges.map((start, i) => ({ start, end: edges[i + 1] ?? clip.to }));
}

/** The crop of one clip over time, in output seconds, with the push-in worked into the zoom. */
export function clipFocus(input: FocusInput): { focus: FocusKey[]; focus2: FocusKey[]; missingPerson: boolean } {
  const { clip, layout, push, fps } = input;
  const pane = layout === "split" ? { w: input.frame.w, h: input.frame.h / 2 } : input.frame;
  const crop = widestCrop(input.source, pane);
  const still: FocusKey = { t: clip.start, x: 0.5, y: 0.5, zoom: 1, ease: "cut" };
  if (layout === "fit") {
    const keys = [still];
    return { focus: keys, focus2: keys, missingPerson: false };
  }
  const shots = shotsOf(input);
  let missingPerson = false;

  const automatic = (shot: Shot): [FocusKey[], FocusKey[]] => {
    const during = <T extends { t: number }>(all: T[]): T[] => all.filter((s) => s.t >= shot.start - 0.02 && s.t < shot.end - 0.02);
    const samples = during(input.faces), subjects = during(input.subjects ?? []);
    const both = layout === "split" ? splitFaces(samples, shot, crop) : undefined;
    if (both) return [[both[0]], [both[1]]];
    if (layout === "split") missingPerson = true;
    return [subjects.length > 0 ? followSubject(subjects, samples, shot, crop) : followFaces(samples, shot, crop), [{ ...still, t: shot.start }]];
  };
  const written = (keys: FocusKey[], shot: Shot): FocusKey[] => {
    const all = keys.map((k) => ({ ...k, ease: k.ease ?? ("smooth" as const) })).sort((a, b) => a.t - b.t);
    const within = all.filter((k) => k.t > shot.start && k.t < shot.end);
    const next = all.find((k) => k.t >= shot.end);
    return [
      { ...focusAt(all, shot.start), t: shot.start, ease: "cut" }, ...within,
      ...(next?.ease === "smooth" && all.some((k) => k.t < shot.end) ? [focusAt(all, shot.end)] : []),
    ];
  };

  const toOutput = (t: number): number => clip.start + (t - clip.from) / clip.speed;
  const finish = (parts: Shot[], keysOf: (shot: Shot, n: number) => FocusKey[]): FocusKey[] => parts.flatMap((shot, n) => {
    const start = n === 0 ? clip.start : Math.round(toOutput(shot.start) * fps) / fps;
    const end = (parts[n + 1] ? Math.round(toOutput(shot.end) * fps) / fps : clip.end) - 1 / fps;
    const keys = keysOf(shot, n).map((k, i) => ({ ...k, t: i === 0 ? start : Math.min(end, toOutput(k.t)) })).filter((k, i, all) => i === 0 || k.t > all[i - 1]!.t);
    if (push > 0 && keys.at(-1)!.t < end) keys.push({ ...keys.at(-1)!, t: end, ease: "smooth" });
    const grow = (t: number): number => 1 + (push * (t - start)) / Math.max(1 / fps, end - start);
    return keys.map((k) => clampKey({ ...k, zoom: (k.zoom ?? 1) * grow(k.t) }, crop));
  });

  // Written keys describe the whole clip; only the push starts again with every shot.
  const place = (keys: FocusKey[]): FocusKey[] => finish(push > 0 ? shots : [{ start: clip.from, end: clip.to }], (shot) => written(keys, shot));

  const needsFaces = input.focus === "auto" || (layout === "split" && !input.focus2);
  const auto = needsFaces ? shots.map(automatic) : [];
  const focus = input.focus === "auto" ? finish(shots, (_, n) => auto[n]![0]) : place(input.focus);
  if (layout !== "split") return { focus, focus2: focus, missingPerson: false };
  return { focus, focus2: input.focus2 ? place(input.focus2) : finish(shots, (_, n) => auto[n]![1]), missingPerson };
}
