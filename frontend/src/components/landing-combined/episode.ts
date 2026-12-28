import { DYNAMIC_EDITS_INTERVIEW } from "@/lib/dynamic-edits-demo";

/**
 * `demo.mp4` holds four synced pictures of the same 12.4 seconds of `DEMO_SOURCE` (lib/demo.ts), side by
 * side: the original 16:9 picture, then real SupoClip renders of its 9:16 clip (captions, Max, Subtle).
 * One file, so the demo can switch between them without losing a frame.
 */
export const DEMO_VIDEO = "/clips/hero/demo.mp4";
export const DEMO_RAW_STILL = "/clips/hero/raw.webp";
export const DEMO_CLIP_STILL = "/clips/hero/clip.webp";

export const RAW = { width: 1280, height: 720 } as const;
export const CLIP = { width: 406, height: 720 } as const;
/** Where each 9:16 picture starts inside `demo.mp4`. `off` is the plain crop of the original. */
export const LOOKS = { off: 464, captions: 1280, max: 1686, subtle: 2092 } as const;
export type Look = keyof typeof LOOKS;

/** Seconds. */
export const EPISODE_LENGTH = 1815;
/** Where the good moments start in the episode. The first one is the clip that plays. */
export const MOMENT_STARTS = [260, 520, 672, 841, 1054, 1369, 1599] as const;

/** Three of them as SupoClip lists them. The scores are illustrative. */
export const RANKED = [
  { at: 260, title: "Publishing every Monday grew listeners 10x", still: DEMO_RAW_STILL, score: 92 },
  { at: 1369, title: "10 million views, yet nobody remembered", still: "/clips/hero/moment-6.webp", score: 87 },
  { at: 841, title: "The £40,000 shopping list", still: "/clips/hero/moment-4.webp", score: 84 },
] as const;

/** Finished clips with sound, all made by SupoClip. The Blender ones are CC BY 3.0 (public/clips/articles/sources.json). */
export const FINISHED = [
  { id: "monday", ...DYNAMIC_EDITS_INTERVIEW.max },
  { id: "film", src: "/clips/articles/ton-1.mp4", poster: "/clips/articles/ton-1.jpg" },
  // The B-roll clip from lib/dynamic-edits-demo.ts, from its second sentence.
  { id: "concert", src: "/clips/hero/concert.mp4", poster: "/clips/hero/concert.webp" },
  { id: "artists", src: "/clips/articles/price-2.mp4", poster: "/clips/articles/price-2.jpg" },
] as const;

export const CREDITS = [
  { title: "Andrew Price, 7 Habits of Effective Artists", url: "https://www.youtube.com/watch?v=vM39qhXle4g" },
  { title: "Interview with Ton Roosendaal", url: "https://www.youtube.com/watch?v=G5CAAY-unN4" },
] as const;
export const CREDITS_LICENSE = { name: "CC BY 3.0", url: "https://creativecommons.org/licenses/by/3.0/" } as const;

export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
