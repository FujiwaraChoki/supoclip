import type { FaceSample, Rect, Shot } from "../types.ts";

/** How long a face may be missed (turned away, covered) and still keep its id. */
const MAX_GAP = 1;
/** How far a face may move between samples, in face sizes per 0.2 s, and how much its size may change. */
const MAX_MOVE = 1, MAX_GROWTH = 1.8;

interface Track { id: string; box: Rect; t: number }

/** Gives the same face the same id from sample to sample. Ids are never reused, and a cut starts new ones. */
export function linkFaces(samples: FaceSample[], shots: Shot[] = []): FaceSample[] {
  let tracks: Track[] = [], count = 0, shot = -1;
  return samples.map(({ t, faces, ...rest }) => {
    const now = shots.findLastIndex((s) => s.start <= t + 0.001);
    if (now !== shot) tracks = [];
    shot = now;
    tracks = tracks.filter((track) => t - track.t <= MAX_GAP);

    const pairs = faces.flatMap((face, index) => tracks.map((track) => ({ index, track, move: movement(track, face, t) })))
      .filter((pair) => pair.move < MAX_MOVE).sort((a, b) => a.move - b.move);
    const matched = new Map<number, Track>();
    for (const { index, track } of pairs) {
      if (!matched.has(index) && ![...matched.values()].includes(track)) matched.set(index, track);
    }
    return {
      ...rest,
      t,
      faces: faces.map((face, index) => {
        let track = matched.get(index);
        if (!track) tracks.push((track = { id: `f${++count}`, box: face, t }));
        track.box = face;
        track.t = t;
        return { ...face, id: track.id };
      }),
    };
  });
}

function movement(track: Track, face: Rect, t: number): number {
  const a = track.box, size = (a.w + face.w) / 2;
  const growth = Math.max(a.w / face.w, face.w / a.w);
  if (growth > MAX_GROWTH) return Infinity;
  // Height and width fractions differ on a wide frame, so each axis is measured in its own face size.
  const dx = (a.x + a.w / 2 - face.x - face.w / 2) / size, dy = (a.y + a.h / 2 - face.y - face.h / 2) / ((a.h + face.h) / 2);
  return Math.hypot(dx, dy) / Math.max(1, (t - track.t) / 0.2);
}
