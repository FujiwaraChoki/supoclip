import type { FaceSample, Rect, Shot, Subject } from "../types.ts";

/** Seconds between two samples where there are no faces to go by. */
const STEP = 0.2;

const inside = (box: Rect, f: Rect): boolean => {
  const x = f.x + f.w / 2, y = f.y + f.h / 2;
  return x >= box.x && x <= box.x + box.w && y >= box.y && y <= box.y + box.h;
};
const nearestIn = <T extends { t: number }>(samples: T[], t: number): T | undefined =>
  samples.reduce<T | undefined>((best, s) => (best && Math.abs(best.t - t) <= Math.abs(s.t - t) ? best : s), undefined);
const mix = (a: Rect, b: Rect, u: number): Rect => {
  const at = (key: keyof Rect): number => a[key] + (b[key] - a[key]) * u;
  return { x: at("x"), y: at("y"), w: at("w"), h: at("h") };
};

/** Two boxes beside each other are two things, or one that has gone somewhere else entirely. */
export const apart = (a: Rect, b: Rect): boolean => a.x + a.w <= b.x || b.x + b.w <= a.x;

/** Models point a little beside a small head. A box the size of a head with only a face next to it means that face. */
function aimed(subject: Subject, faces: Rect[]): Subject {
  if (faces.some((f) => inside(subject, f))) return subject;
  const off = (f: Rect) => ({ x: f.x + f.w / 2 - subject.x - subject.w / 2, y: f.y + f.h / 2 - subject.y - subject.h / 2 });
  const beside = faces.filter((f) => Math.abs(off(f).x) < 1.25 * subject.w && Math.abs(off(f).y) < subject.h && subject.h > 0.6 * f.h && subject.h < 2.5 * f.h);
  const [face] = beside.sort((a, b) => Math.abs(off(a).x) - Math.abs(off(b).x));
  return face ? { ...subject, x: subject.x + off(face).x, y: subject.y + off(face).y } : subject;
}

/** A face that belongs to the subject belongs to it whole. */
const withFaces = (box: Rect, faces: Rect[]): Rect => faces.filter((f) => inside(box, f)).reduce<Rect>((all, f) => {
  const x = Math.min(all.x, f.x), y = Math.min(all.y, f.y);
  return { x, y, w: Math.max(all.x + all.w, f.x + f.w) - x, h: Math.max(all.y + all.h, f.y + f.h) - y };
}, { x: box.x, y: box.y, w: box.w, h: box.h });

/** Where a subject has gone by the time of another sample, if there is a face in it to tell by. */
function carried(subject: Subject, faces: FaceSample[], now: FaceSample | undefined): Rect | undefined {
  const then = nearestIn(faces, subject.t)?.faces.filter((f) => f.id !== undefined && inside(subject, f)) ?? [];
  const face = then.reduce<typeof then[number] | undefined>((a, b) => (a && a.w * a.h >= b.w * b.h ? a : b), undefined);
  const moved = now?.faces.find((f) => f.id === face?.id && face !== undefined);
  return face && moved && { ...subject, x: subject.x + moved.x - face.x, y: subject.y + moved.y - face.y };
}

/**
 * Subjects are named for a few moments only. This fills in the time between them, shot by shot: a face takes its box
 * along wherever it goes, and anything else glides from one box to the next. Between boxes that lie apart it jumps halfway.
 */
export function trackSubjects(subjects: Subject[], faces: FaceSample[], shots: Shot[]): Subject[] {
  if (subjects.length === 0) return [];
  const sorted = subjects.toSorted((a, b) => a.t - b.t).map((s) => aimed(s, nearestIn(faces, s.t)?.faces ?? []));
  const whole = { start: 0, end: Math.max(sorted.at(-1)!.t, faces.at(-1)?.t ?? 0, shots.at(-1)?.end ?? 0) + STEP };
  return (shots.length > 0 ? shots : [whole]).flatMap((shot) => {
    const during = <T extends { t: number }>(all: T[]): T[] => all.filter((s) => s.t >= shot.start - 1e-6 && s.t < shot.end);
    const named = during(sorted), seen = during(faces);
    if (named.length === 0) return [];
    const samples = seen.length > 0 ? seen : Array.from({ length: Math.ceil((shot.end - shot.start) / STEP) }, (_, i): FaceSample => ({ t: shot.start + i * STEP, faces: [] }));
    return samples.map((now): Subject => {
      const before = named.findLast((s) => s.t <= now.t) ?? named[0]!, after = named.find((s) => s.t > now.t) ?? named.at(-1)!;
      const u = after.t > before.t ? Math.min(1, Math.max(0, (now.t - before.t) / (after.t - before.t))) : 0;
      const a = carried(before, seen, now), b = carried(after, seen, now);
      const [from, to] = [a ?? (b && !apart(before, after) ? b : before), b ?? (a && !apart(before, after) ? a : after)];
      return { t: now.t, ...withFaces(mix(from, to, apart(from, to) ? Math.round(u) : u), now.faces) };
    });
  });
}
