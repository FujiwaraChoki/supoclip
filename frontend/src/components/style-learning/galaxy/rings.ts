/** Which ring a clip is on, and where. Pure: the scene only eases towards what comes out of here. */

/** Radius in units of the scene, how far it leans towards the viewer and to the side, and how fast it turns. */
export type Ring = { radius: number; lean: number; roll: number; speed: number };

/** One ring per style. Neighbours lean and turn against each other, so two or three never lie on one line. */
export const RINGS: readonly Ring[] = [
  { radius: 1.06, lean: 0.4, roll: -0.17, speed: 0.3 },
  { radius: 0.9, lean: 0.5, roll: 0.24, speed: -0.26 },
  { radius: 0.8, lean: -0.46, roll: 0.06, speed: 0.34 },
  { radius: 1.0, lean: 0.2, roll: 0.34, speed: -0.22 },
  { radius: 0.68, lean: 0.62, roll: -0.36, speed: 0.4 },
  { radius: 0.94, lean: -0.24, roll: -0.3, speed: -0.3 },
];
/** Where clips wait their turn, or for a style they belong to. */
export const CAROUSEL: Ring = { radius: 1.12, lean: 0.36, roll: 0.05, speed: 0.3 };
/** Where a clip that matches no other drifts off. */
export const DRIFT: Ring = { radius: 1.45, lean: 0.25, roll: -0.08, speed: 0.08 };

export const ringOf = (group: number) => group % RINGS.length;

/**
 * The angle of every clip, evenly spread over its ring in the order they came. A group is a guess until the run is
 * ready, so this is worked out again whenever one changes.
 */
export function spreadOnRings(groups: ReadonlyMap<string, number>): Map<string, number> {
  const sizes = new Map<number, number>();
  for (const group of groups.values()) sizes.set(ringOf(group), (sizes.get(ringOf(group)) ?? 0) + 1);
  const taken = new Map<number, number>();
  const angles = new Map<string, number>();
  for (const [clip, group] of groups) {
    const ring = ringOf(group);
    const place = taken.get(ring) ?? 0;
    taken.set(ring, place + 1);
    angles.set(clip, (place / sizes.get(ring)!) * Math.PI * 2);
  }
  return angles;
}
