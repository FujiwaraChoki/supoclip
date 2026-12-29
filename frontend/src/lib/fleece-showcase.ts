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
  id: "story" | "action" | "words";
  standard: FleeceVideo;
  fleece: FleeceVideo;
  /** Who made the footage, where its licence asks for it. */
  credit?: string;
};

const BASE = "/tours/fleece";
const video = (name: string): FleeceVideo => ({ src: `${BASE}/${name}.mp4`, poster: `${BASE}/${name}.webp` });
const pair = (name: string) => ({ standard: video(`${name}-standard`), fleece: video(`${name}-fleece`) });
const BLENDER = "Film: (CC) Blender Foundation | studio.blender.org";

/** The scene behind it all: the "Meet Fleece." shot of the launch film without its titles, forward then back so it loops. */
export const FLEECE_MEADOW: FleeceVideo = video("meadow");

/** The launch film. Its files are cached for good, so a new cut gets a new folder. */
const FILM = "https://pub-314b53c7628942c2901e78d15a8ce0b7.r2.dev/launch/fleece-v2";
export const FLEECE_FILM = { src: `${FILM}/film.mp4`, credits: `${FILM}/credits.txt` };

export const FLEECE_CHAPTERS: readonly FleeceChapter[] = [
  { id: "story", ...pair("talk") },
  { id: "action", ...pair("action"), credit: BLENDER },
  { id: "words", ...pair("words") },
];
