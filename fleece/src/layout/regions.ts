import type { Box, RegionName } from "../types.ts";
import { overlap, type CaptionSlot, type FrameLayout } from "./safe-areas.ts";

/** Faces on the finished frame at one moment (output seconds), and the thing being shown, if it is known. `small`: the picture, where it does not fill the frame. `writing`: lines of text in the picture. `busy`: how much there is to see in each strip of it, from 0 to 1. */
export interface FacesAt { t: number; boxes: Box[]; subject?: Box; small?: Box; writing?: Box[]; busy?: { box: Box; share: number }[] }

export interface Placed { start: number; end: number; box: Box }
export const meet = (a: { start: number; end: number }, b: { start: number; end: number }): boolean => Math.min(a.end, b.end) - Math.max(a.start, b.start) > 1e-6;

/** Prices are per second on screen, so that they add up against the price of a move. */
const FACE = 2.4;
/** Captions belong low in the picture. This is what 1000 pixels away from there cost. */
const AWAY = 0.4;
/** Across a forehead they hide nothing, but look worse than on the chest. */
const BROW = 0.25;

/** Covering all of the thing being shown, compared with covering a face. A caption across something large hides little of it. */
const SUBJECT = 0.4;

/**
 * How much a box would spoil the picture, from 0 to 1. A bit of the eyes or the mouth is nearly as bad as all of them;
 * a chin hardly counts.
 */
function spoils({ boxes, subject }: FacesAt, box: Box): number {
  const area = (f: Box): number => f.w * f.h;
  const largest = Math.max(...boxes.map(area));
  return Math.min(1, boxes.reduce((sum, f) => {
    const features = { ...f, y: f.y + f.h * 0.2, h: f.h * 0.63 };
    const part = overlap(features, box) / area(features);
    const spoiled = 0.7 * Math.min(1, 6 * part) + 0.15 * part + (0.15 * overlap(f, box)) / area(f);
    return sum + (spoiled * area(f)) / largest;
  }, subject ? (SUBJECT * overlap(subject, box)) / area(subject) : 0));
}

/** The same for a while: nothing hidden is 0, eyes or mouths hidden all the time is 1. */
const facesHidden = (during: FacesAt[], box: Box): number => during.reduce((sum, at) => sum + spoils(at, box), 0) / Math.max(1, during.length);

/** A scene is drawn around the middle of its box, and the rows at the edges are often empty. */
function hiddenByScene(during: FacesAt[], box: Box): number {
  const middle = { ...box, y: box.y + box.h * 0.2, h: box.h * 0.6 };
  return (facesHidden(during, box) + facesHidden(during, middle)) / 2;
}

/** Text on a slide or a table that is shown small, with free space above and below it. */
const ON_SMALL = 0.5;
const coversSmall = (during: FacesAt[], box: Box): number =>
  (ON_SMALL * during.reduce((sum, { small }) => sum + (small ? overlap(small, box) / (box.w * box.h) : 0), 0)) / Math.max(1, during.length);

/** Two texts on top of each other cannot be read. Lines are thin and have space around them, so a third of the box is as bad as all of it.
 * Dear enough that somebody's name on screen for three seconds moves the captions of half a minute out of its way. */
const ON_WRITING = 2;
const coversWriting = (during: FacesAt[], box: Box): number =>
  (ON_WRITING * during.reduce((sum, { writing = [] }) => sum + Math.min(1, (3 * writing.reduce((area, line) => area + overlap(line, box), 0)) / (box.w * box.h)), 0)) / Math.max(1, during.length);

/** Piano keys, the buttons of a phone, hands at work: where nobody's face is on screen, that is what people look at, and the
 * empty part beside it is free. */
const ON_BUSY = 0.3;
const coversBusy = (during: FacesAt[], box: Box): number =>
  (ON_BUSY * during.reduce((sum, { boxes, busy = [] }) => sum + (boxes.length > 0 ? 0 : busy.reduce((all, strip) => all + (strip.share * overlap(strip.box, box)) / (box.w * box.h), 0)), 0)) / Math.max(1, during.length);

/** A headline on two wrestlers hides their grips. Of the box, how much lies on what is shown: beside something small there is room, and on something
 * that fills the frame every place is as good as the other. */
const ON_SUBJECT = 0.5;
const coversSubject = (during: FacesAt[], box: Box): number =>
  (ON_SUBJECT * during.reduce((sum, { subject }) => sum + (subject ? overlap(subject, box) / Math.min(box.w * box.h, subject.w * subject.h) : 0), 0)) / Math.max(1, during.length);

/** What one second of captions in this box costs. A place the project asks for is worth any face. */
function captionCost(box: Box, during: FacesAt[], layout: FrameLayout, position: "auto" | CaptionSlot): number {
  const away = (AWAY * Math.abs(box.y - layout.captions[position === "auto" ? "bottom" : position].y)) / 1000;
  if (position !== "auto") return away === 0 ? 0 : 2 + away;
  const brow = during.filter(({ boxes }) => boxes.some((f) => overlap({ ...f, h: f.h * 0.2 }, box) > 0)).length / Math.max(1, during.length);
  return away + FACE * facesHidden(during, box) + BROW * brow + coversSmall(during, box) + coversWriting(during, box) + coversBusy(during, box);
}

/** The faces seen between two moments. They are sampled a few times a second, so a short moment takes the nearest sample. */
function facesDuring(faces: FacesAt[], start: number, end: number): FacesAt[] {
  const during = faces.filter((f) => f.t >= start - 1e-6 && f.t < end);
  if (during.length > 0) return during;
  return faces.filter((f) => Math.abs(f.t - start) < 0.15).sort((a, b) => Math.abs(a.t - start) - Math.abs(b.t - start)).slice(0, 1);
}

/** Closer to a scene than this, in pixels, captions and scene read like one text. What one second of that costs. */
const NEAR = 80, CROWDED = 0.2;
const crowds = (caption: Box, scene: Box): boolean => overlap(scene, { ...caption, y: caption.y - NEAR, h: caption.h + 2 * NEAR }) > 0;
/** A scene leaves its three usual heights only for a reason, such as room for the captions beside it. */
const SLID = 0.08;

/**
 * The best place for a scene, from the regions its template allows and the heights between them ("center"). It weighs
 * the faces it would cover against pushing the captions somewhere worse. Undefined when another scene is in the way
 * everywhere.
 */
export function chooseRegion(scene: { start: number; end: number; regions: RegionName[] }, layout: FrameLayout, faces: FacesAt[], others: Placed[], captions: "auto" | CaptionSlot | undefined): { region: RegionName; box: Box; /** Of the faces: 0 is nothing, 1 is eyes and mouths all the time. */ hidden: number; /** Of the box, how much lies on the picture's own words: 1 is as bad as it gets. */ written: number } | undefined {
  const during = facesDuring(faces, scene.start, scene.end);
  const near = others.filter((o) => meet(o, scene));
  const costs = layout.scenePlaces.filter(({ region, box }) => scene.regions.includes(region) && !near.some((o) => overlap(o.box, box) > 0)).map(({ region, box }) => {
    const free = layout.captionPlaces.filter((place) => overlap(place, box) === 0);
    const pushed = captions === undefined ? 0 : Math.min(FACE, ...free.map((place) => captionCost(place, during, layout, captions) + (crowds(place, box) ? CROWDED : 0)));
    const hidden = hiddenByScene(during, box);
    return { region, box, hidden, written: coversWriting(during, box) / ON_WRITING, cost: 3 * hidden + coversSubject(during, box) + coversSmall(during, box) + coversWriting(during, box) + coversBusy(during, box) + pushed + scene.regions.indexOf(region) * 0.01 + (box === layout.regions[region] ? 0 : SLID) };
  });
  const best = costs.sort((a, b) => a.cost - b.cost)[0];
  return best && { region: best.region, box: best.box, hidden: best.hidden, written: best.written };
}

/** Where the captions of the whole video stand when no scene is in their way: they keep that height, so it has to suit every face in it. */
export function captionHome(layout: FrameLayout, faces: FacesAt[], position: "auto" | CaptionSlot): Box {
  const costs = layout.captionPlaces.map((place) => captionCost(place, faces, layout, position));
  return layout.captionPlaces[costs.indexOf(Math.min(...costs))]!;
}

/** People read captions without looking for them, so they keep one height for the whole clip: a move costs more than a face
 * that is covered for a while. Only when a small camera fills the whole picture do they go with it, even for a word or two. */
const MOVE = 40, MOVE_AT_LEAP = 0.5;
/** When the headline goes, its place may be the only one that is not on a face. The same where the picture shrinks between two blurred bars, becomes two pictures, or fills the frame again. Only for a much better one, and a
 * better one still in a clip that changes its shape again and again. */
const MOVE_AT_CHANGE = 3, MOVE_AT_MANY = 5, MANY = 3;
/** Lying on a scene is worse than anything else, but a scene shows next to nothing in its first and last moment. */
const ON_SCENE = 20, FADE = 0.15;

export interface CaptionPlace { box: Box; /** The usual place it is nearest to. */ region: CaptionSlot }

/** One place per caption group: off the scenes, off eyes and mouths, close to the usual place and with as few moves as possible. `changes`: when the headline goes or the whole picture gets another shape. */
export function placeCaptions(groups: { start: number; end: number }[], layout: FrameLayout, faces: FacesAt[], scenes: Placed[], position: "auto" | CaptionSlot = "auto", leaps: number[] = [], changes: number[] = []): CaptionPlace[] {
  const places = layout.captionPlaces;
  // Shortest path through groups x places. before[p] is where captions that are now in place p came from.
  const change = changes.length > MANY ? MOVE_AT_MANY : MOVE_AT_CHANGE;
  let costs = places.map(() => 0);
  const steps = groups.map((group, i) => {
    const since = (t: number): boolean => t > groups[i - 1]!.start && t <= group.start + 0.05;
    const move = i === 0 ? 0 : leaps.some(since) ? MOVE_AT_LEAP : changes.some(since) ? change : MOVE;
    const cheapest = costs.indexOf(Math.min(...costs));
    const before = places.map((_, p) => (costs[p]! <= costs[cheapest]! + move ? p : cheapest));
    const during = facesDuring(faces, group.start, group.end), around = scenes.filter((s) => meet({ start: s.start + FADE, end: s.end - FADE }, group));
    costs = places.map((box, p) => costs[before[p]!]! + (before[p] === p ? 0 : move)
      + (captionCost(box, during, layout, position) + (around.some((s) => crowds(box, s.box)) ? CROWDED : 0)) * (group.end - group.start)
      + (around.some((s) => overlap(s.box, box) > 0) ? ON_SCENE : 0));
    return before;
  });
  let place = costs.indexOf(Math.min(...costs));
  const path: CaptionPlace[] = [];
  for (const before of steps.toReversed()) {
    const box = places[place]!;
    path.unshift({ box, region: nearestSlot(box, layout) });
    place = before[place]!;
  }
  return path;
}

const nearestSlot = (box: Box, { captions }: FrameLayout): CaptionSlot =>
  (Object.keys(captions) as CaptionSlot[]).reduce((a, b) => (Math.abs(captions[b].y - box.y) < Math.abs(captions[a].y - box.y) ? b : a));
