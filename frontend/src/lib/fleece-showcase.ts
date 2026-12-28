/**
 * The side-by-side clips of the Fleece tour (components/tours/fleece-showcase.tsx): one public video, made into
 * clips by the standard renderer and by Fleece with the same settings (Edits on Bold). Each picks its own cut, so the
 * two can start a few seconds apart. Real SupoClip output, only shortened to the same length and scaled to 540x960 (H.264, AAC). Files live in public/tours/fleece/.
 *
 * Sources: DEMO_SOURCE (lib/demo.ts), and Blender Studio's open films, CC BY: "(CC) Blender Foundation | studio.blender.org".
 */
export type FleeceVideo = { src: string; poster: string };
export type FleeceChapter = {
  /** Key under `tours.fleece.chapters`. */
  id: "story" | "action" | "words" | "critic";
  standard: FleeceVideo;
  fleece: FleeceVideo;
  /** Who made the footage, where its licence asks for it. */
  credit?: string;
  /** Lists what Fleece looks at before a clip is done. */
  checks?: boolean;
};

const BASE = "/tours/fleece";
const video = (name: string): FleeceVideo => ({ src: `${BASE}/${name}.mp4`, poster: `${BASE}/${name}.webp` });
const pair = (name: string) => ({ standard: video(`${name}-standard`), fleece: video(`${name}-fleece`) });
const BLENDER = "Film: (CC) Blender Foundation | studio.blender.org";

export const FLEECE_CHAPTERS: readonly FleeceChapter[] = [
  { id: "story", ...pair("talk") },
  { id: "action", ...pair("action"), credit: BLENDER },
  { id: "words", ...pair("words") },
  { id: "critic", ...pair("talk"), checks: true },
];
