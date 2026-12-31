import type { StudioClip } from "@/components/landing/editor-section";

/**
 * Real SupoClip output (edits set to Bold): four episodes from the JRE Clips channel and the clips they became,
 * scaled down for the web in public/clips/landing. Keep times and titles in sync with the files.
 */
export interface Clip {
  id: string;
  /** The title SupoClip wrote and burned in. */
  title: string;
  /** Where the clip starts in the episode, in seconds. */
  at: number;
  src: string;
  poster: string;
}

export interface Episode {
  id: string;
  name: string;
  /** Length of the whole episode. */
  seconds: number;
  /** A few seconds of the untouched 16:9 episode, and its first frame. */
  raw: string;
  still: string;
  /** At least three: one per piece the episode is cut into. The second is the one phones show whole. */
  clips: Clip[];
}

const file = (name: string, type: "mp4" | "webp") => `/clips/landing/${name}.${type}`;

/** A picture from the middle of a clip, once its title is gone. Not every clip has one. */
export const still = (id: string) => file(`${id}-mid`, "webp");

const episode = (id: string, name: string, seconds: number, clips: [title: string, at: number][]): Episode => ({
  id,
  name,
  seconds,
  raw: file(id, "mp4"),
  still: file(id, "webp"),
  clips: clips.map(([title, at], i) => ({ id: `${id}-${i + 1}`, title, at, src: file(`${id}-${i + 1}`, "mp4"), poster: file(`${id}-${i + 1}`, "webp") })),
});

export const EPISODES: Episode[] = [
  episode("space", "Shatner in space", 923, [
    ["Space changed how space traveler William Shatner saw Earth", 811],
    ["Why William Shatner broke down after returning from space", 658],
    ["Floating with no sense of balance", 488],
  ]),
  episode("mars", "Pyramids on Mars", 985, [
    ["The NASA image looks stranger zoomed in", 35],
    ["Could this Martian crater hold a lake?", 630],
    ["Could this Mars feature be a pyramid?", 871],
    ["Why Mars pyramids sit beside craters", 729],
    ["Mars’s crater has one odd bump", 401],
  ]),
  episode("octopus", "Octopuses", 459, [
    ["An octopus grabbed an eagle", 2],
    ["Some say octopuses came from space", 205],
    ["An octopus moves into a fisheries biologist's living room", 129],
  ]),
];

export const ALL_CLIPS = EPISODES.flatMap(({ name, clips }) => clips.map((clip) => ({ ...clip, episode: name })));

const find = (id: string) => ALL_CLIPS.find((clip) => clip.id === id)!;

/** What SupoClip did in one clip, read off its frames. The episode takes `sourceSeconds` for the same moment. */
export const EDIT_KINDS = ["title", "frame", "zoom", "picture", "caption"] as const;
export interface Edit {
  kind: (typeof EDIT_KINDS)[number];
  from: number;
  to: number;
  text?: string;
  /** A square still of the moment, repeated along the block like a filmstrip. */
  still?: string;
}
export const ANATOMY: { clip: Pick<Clip, "title" | "src" | "poster">; seconds: number; sourceSeconds: number; edits: Edit[] } = {
  clip: { title: find("octopus-2").title, src: file("edits", "mp4"), poster: file("edits", "webp") },
  seconds: 15.5,
  sourceSeconds: 31,
  edits: [
    { kind: "title", from: 0, to: 2.5, text: "Some say octopuses came from space" },
    { kind: "frame", from: 0, to: 2.5, text: "Guest", still: file("edits-1", "webp") },
    { kind: "frame", from: 2.5, to: 3.4, text: "Joe", still: file("edits-2", "webp") },
    { kind: "frame", from: 3.4, to: 7, text: "Guest", still: file("edits-3", "webp") },
    { kind: "frame", from: 8.1, to: 15.5, text: "Guest", still: file("edits-5", "webp") },
    { kind: "zoom", from: 5.8, to: 7 },
    { kind: "zoom", from: 8.4, to: 10.2 },
    { kind: "zoom", from: 12.9, to: 15.5 },
    { kind: "picture", from: 7, to: 8.1, text: "Octopus", still: file("edits-4", "webp") },
    { kind: "caption", from: 0, to: 2.5, text: "There are people that actually believe they are from out of space" },
    { kind: "caption", from: 2.5, to: 3.4, text: "What do you think about that?" },
    { kind: "caption", from: 3.5, to: 5.6, text: "I think I believe in life outside of Earth" },
    { kind: "caption", from: 5.6, to: 8.1, text: "but I don't necessarily think that octopus came from that" },
    { kind: "caption", from: 8.1, to: 10.2, text: "I think they have other cephalopods like" },
    { kind: "caption", from: 10.2, to: 12.9, text: "there are other cephalopods that they're related to genetically" },
    { kind: "caption", from: 12.9, to: 15.5, text: "squid and cuttlefish and things like that" },
  ],
};

export const STUDIO_CLIPS: StudioClip[] = [
  {
    ...find("space-2"),
    duration: "0:23",
    previewSeconds: 23,
    segments: ["0:00 – 0:12", "0:15 – 0:23"],
    words: [
      { word: "myself", start: 7.9, end: 8.6 },
      { word: "weeping", start: 8.6, end: 9.5 },
      { word: "uncontrollably", start: 10.1, end: 11.2 },
    ],
  },
  { ...find("octopus-2"), duration: "0:15", previewSeconds: 15, segments: ["0:00 – 0:08", "0:10 – 0:15"], words: [{ word: "octopus", start: 7, end: 7.4 }, { word: "came", start: 7.4, end: 7.7 }, { word: "from", start: 7.7, end: 7.9 }, { word: "that", start: 7.9, end: 8 }] },
].map(({ title, ...clip }) => ({ ...clip, hook: title }));

export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
