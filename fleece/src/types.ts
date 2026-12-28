/** Shared contracts. Every module depends on this file and none of them on each other's internals. */
import type { Problem } from "./errors.ts";

// ───────────────────────────── Project: what people, Studio and the AI write ─────────────────────────────

/**
 * A moment on the finished video's timeline.
 *
 *   1.5 or "1.5s"        seconds from the start of the video
 *   "@start" "@end"      start and end of the video (inside a template: of the scene)
 *   "@w12"               when word 12 of the main source starts ("@w12.end": when it ends)
 *   "@guest:w12"         word 12 of the source called "guest"
 *   "@'thousand'"        first time that word is spoken ("@'thousand'#2": the second time)
 *   "@w12 +0.3s"         any of the above plus or minus an offset
 */
export type TimeExpr = number | string;

export interface Word {
  text: string;
  /** Seconds in the source file. */
  start: number;
  end: number;
  speaker?: string;
}

/** Fractions of the source frame, 0 to 1, from the top left. */
export interface Rect { x: number; y: number; w: number; h: number }

export interface FaceSample {
  t: number;
  faces: (Rect & { score?: number; id?: string })[];
  /** How dark, middling and bright the picture is, 0 to 1: the darkest and the brightest hundredth, and the middle. */
  light?: { low: number; mid: number; high: number };
}

export interface Shot { start: number; end: number }

/** What the viewer has to see at a moment of the source: the face of whoever speaks, or the thing that is being shown. */
export interface Subject extends Rect { t: number }

export interface Source {
  path: string;
  words?: Word[];
  shots?: Shot[];
  faces?: FaceSample[];
  /** A few per shot are enough. Where they are given, crops follow them instead of choosing among the faces. */
  subjects?: Subject[];
}

export type ClipLayout = "fill" | "fit" | "split";

/**
 * Where the crop looks. x and y are the centre of interest as fractions of the source frame; zoom 1 is the widest crop.
 * `ease` says how the key is reached: "smooth" (the default) glides there from the key before, "cut" jumps.
 */
export interface FocusKey { t: number; x: number; y: number; zoom?: number; ease?: "cut" | "smooth" }

/**
 * Cuts between wider and closer crops of the same footage, on the words that matter, the way an editor cuts a talk that
 * was filmed with one camera. Needs words and faces. Times are source seconds.
 */
export interface Framing {
  /** How often, and how close: "calm" for serious talks, "max" for the loudest ones. Default "bold". */
  energy?: "calm" | "bold" | "max";
  /** Where speech has been cut out of the footage already. The picture jumps there; a change of size turns that into a cut. */
  jumps?: number[];
  /** Stretches in which the footage shows several pictures in one frame, such as a webcam over a game. They are left whole, but the face in `face` fills the frame when it reacts, unless they are `still`: a call or a lesson, not a stream. `read`: every part of what is under the camera counts, as on a chess board, so text stands on the camera. */
  panels?: { start: number; end: number; face?: Rect; still?: boolean; read?: boolean }[];
  /** Stretches in which the footage is a smaller picture over a blurred copy of itself, and the picture's box (fractions). Text goes beside it. */
  fitted?: { start: number; end: number; picture: Rect }[];
  /** Lines of writing in the footage (code, a slide, a sign) and when they are there. Captions and headlines keep off them where they can. */
  writing?: { start: number; end: number; box: Rect }[];
  /** How much there is to see in equal strips of the footage from top to bottom, 0 to 1. Captions prefer the empty ones while nobody's face is on screen. */
  busy?: { start: number; end: number; strips: number[] }[];
}

/** One piece of footage. Clips play back to back in order; together they are the length of the video. */
export interface Clip {
  source?: string; // default "main"
  /** Source seconds, or a word of that source: "@w12", "@w40.end". */
  from: number | string;
  to: number | string;
  speed?: number;
  layout?: ClipLayout;
  /** "auto" follows faces shot by shot. Key times are source seconds. */
  focus?: "auto" | FocusKey[];
  /** Second crop for layout "split" (bottom half). */
  focus2?: FocusKey[];
  /** Slow push-in over each shot, as a fraction: 0.05 is 5%. */
  push?: number;
  framing?: Framing;
  /** "auto" gives flat or dark footage the range of light that a phone screen needs, shot by shot. It needs `light` in the faces. */
  grade?: "auto";
  volume?: number;
}

export type RegionName = "top" | "center" | "bottom" | "full";

export interface SceneItem {
  id: string;
  /** "chart@1". The version is required in saved projects so old videos keep their look. */
  template: string;
  start: TimeExpr;
  end: TimeExpr;
  /** "auto" picks the free region: away from faces and captions. */
  region?: RegionName | "auto";
  props: Record<string, unknown>;
  /** When each named part lands: { value: "@w101", "items.0": "@w12" }. */
  at?: Record<string, TimeExpr>;
  /** The spoken words, or a description of what is on screen, that prove the facts shown. "given": somebody else wrote the words and answers for them. */
  evidence?: { kind: "speech" | "screen" | "given"; text: string };
  /** Theme overrides for this scene only, for example { accent: "#FF7A00" }. */
  colors?: Partial<ThemeColors>;
}

/** B-roll: a picture or a video placed over the footage and under the scenes. */
export interface MediaItem {
  id: string;
  path: string;
  start: TimeExpr;
  end: TimeExpr;
  region?: RegionName;
  /** Seconds into the video file. */
  from?: number;
  /** "auto" fills the region when `subject` survives that, and otherwise shows as much as it needs over a blurred copy. */
  fit?: "cover" | "contain" | "auto";
  /** What has to stay in view, as fractions of the picture. Default: its middle. */
  subject?: Rect;
  /** Slow zoom for still pictures. */
  push?: number;
  /** How it arrives: a plain cut (the default), sliding in from the side, or shrinking into place. The last two bring a swoosh. */
  enter?: Entrance;
  /** Who made it and the licence, in small letters while it is shown: "Photo: Jane Doe, CC BY 4.0". */
  credit?: string;
}

export type Entrance = "cut" | "slide" | "zoom";

export interface CaptionsOptions {
  /** A template of kind "caption": "caption-pop@1". */
  template?: string;
  /** A number is the height of their middle, from 0 at the top to 1. */
  position?: "auto" | "top" | "center" | "bottom" | number;
  maxWords?: number;
  maxChars?: number;
  /** Words to colour, as word references: "@w12". */
  highlight?: string[];
  /** Corrected spellings by word reference. An empty string hides the word. */
  replace?: Record<string, string>;
  /** An emoji behind a word, by word reference: { "@w12": "🐻" }. */
  emojis?: Record<string, string>;
}

/** How loud the video is, ten times a second, as one digit each from 0 to 9. `y` is the middle of the bars, from the top. */
export interface Wave { levels: string; color?: string; y?: number }

export interface Punch { at: TimeExpr; amount?: number; hold?: number }

export interface SoundItem { sound: string; at: TimeExpr; volume?: number }

export interface AudioOptions {
  /** Volume of the footage's own sound. */
  voice?: number;
  music?: { path: string; volume?: number; from?: number; duck?: boolean; fadeIn?: number; fadeOut?: number };
  /** Extra cues: a built-in sound name or a file path. */
  sounds?: SoundItem[];
  /** Volume of the sounds that templates bring along. false turns them off. */
  sfx?: number | false;
  /** Integrated loudness in LUFS, and the true peak ceiling in dBTP. */
  loudness?: number;
  truePeak?: number;
}

export interface Project {
  fleece: 1;
  size?: { width: number; height: number }; // default 1080 x 1920
  fps?: number; // default 30
  theme?: string | Theme; // default "bold"
  /** "main" is the default source. */
  sources: Record<string, Source>;
  clips: Clip[];
  scenes?: SceneItem[];
  media?: MediaItem[];
  captions?: CaptionsOptions | false;
  punches?: Punch[];
  /** The voice as moving bars, for a recording without a picture of its own. Hidden while a picture is shown. */
  wave?: Wave;
  audio?: AudioOptions;
  /** Template files that travel with the project, by "name@version". Same rules and checks as the built-in ones. */
  templates?: Record<string, string>;
}

// ───────────────────────────── Themes ─────────────────────────────

export interface ThemeColors {
  accent: string;
  accent2: string;
  text: string;
  /** Text and outlines on bright surfaces. */
  ink: string;
  surface: string;
  good: string;
  bad: string;
}

export interface Theme {
  name: string;
  /** Whose outlines, shadows and surfaces to use: the name of a built-in theme. Default "bold". */
  look?: string;
  /** Font families from fonts/, best first. */
  fonts: { display: string; body: string };
  colors: ThemeColors;
  /** Corner radius and outline width in design pixels. */
  radius: number;
  stroke: number;
  uppercase: boolean;
  /** Speeds every entrance up or down: 1 is normal, 1.3 is calmer. */
  motion: number;
}

// ───────────────────────────── Templates ─────────────────────────────

export type PropType = "text" | "number" | "boolean" | "choice" | "color" | "emoji" | "image" | "list";

export interface PropSpec {
  name: string;
  type: PropType;
  required: boolean;
  description: string;
  default?: unknown;
  /** Characters for text, value for numbers, entries for lists. */
  min?: number;
  max?: number;
  choices?: string[];
  /** Numbers and names in it must be backed by speech or the screen. */
  fact: boolean;
  /** It appears at a spoken word, so `at.<name>` (or `at["<name>.0"]`) should be set. */
  lands: boolean;
  /** Fields of a list entry. */
  fields?: PropSpec[];
}

export interface TemplateInfo {
  name: string;
  version: number;
  kind: "scene" | "caption";
  /** When to pick it, and when not to. This text is what the AI reads. */
  use: string;
  avoid?: string;
  /** Allowed time on screen, in seconds. */
  min: number;
  max: number;
  /** The last part to land stays at least this long. */
  hold: number;
  /** It shows the spoken words themselves, so captions do not repeat them. */
  verbatim: boolean;
  regions: RegionName[];
  props: PropSpec[];
  /** A working example, used by docs, golden frames and previews. */
  example: { props: Record<string, unknown>; at?: Record<string, number>; duration: number };
}

export interface Template extends TemplateInfo {
  /** "chart@1" */
  id: string;
  sha256: string;
  css: string;
  /** Inner HTML of <scene>, still with {{placeholders}} and attributes. */
  html: string;
  file?: string;
}

export type SoundName =
  | "pop" | "tick" | "whoosh" | "swoosh" | "impact" | "riser" | "ding" | "type" | "cash" | "buzz" | "sparkle" | "thud";

/** A sound on the finished video's timeline (seconds). In an ExpandedScene, seconds from the scene start. */
export interface SoundCue { sound: SoundName | (string & {}); at: number; volume: number }

/** A template with its props filled in: safe HTML with every time already resolved. */
export interface ExpandedScene {
  html: string;
  css: string;
  cues: SoundCue[];
  /** Moment by which every entrance has finished, in seconds from the scene start. Previews and checks look here. */
  settled: number;
  /** Absolute paths of pictures the HTML refers to, by the URL used in it ("/assets/<hash>"). */
  assets: Record<string, string>;
}

// ───────────────────────────── Resolved video: what the renderers read ─────────────────────────────

/** Pixels in the 1080-wide design space. */
export interface Box { x: number; y: number; w: number; h: number }

export interface OutputWord { ref: string; text: string; start: number; end: number; speaker?: string }

/** What becomes black, how far the rest is stretched, how much the middle is lifted, and how much colour is added. */
export interface Grade { start: number; end: number; black: number; stretch: number; gamma: number; colour: number }

export interface ResolvedClip {
  source: string;
  path: string;
  /** Source seconds. */
  from: number;
  to: number;
  speed: number;
  /** Output seconds, on exact frame boundaries. */
  start: number;
  end: number;
  layout: ClipLayout;
  /** Output seconds, at least one key each, first key at `start`. */
  focus: FocusKey[];
  focus2: FocusKey[];
  /** Light and colour, by stretches in output seconds. Outside of them the footage is as it was. */
  grade?: Grade[];
  volume: number;
}

export interface ResolvedLayer {
  id: string;
  kind: "scene" | "caption";
  template: Template;
  start: number;
  end: number;
  box: Box;
  region: RegionName;
  colors: Partial<ThemeColors>;
  props: Record<string, unknown>;
  /** Seconds from the layer start. */
  anchors: Record<string, number>;
  expanded: ExpandedScene;
}

export interface ResolvedMedia {
  id: string; path: string; kind: "image" | "video"; start: number; end: number; box: Box; from: number; fit: "cover" | "contain"; push: number;
  /** The middle of what is shown, as fractions of the picture. */
  at: { x: number; y: number };
  /** The picture itself, when it does not fill `box`: around it is a blurred copy. */
  front?: Box;
  enter: Entrance;
}

export interface ResolvedVideo {
  /** Output pixels. Layers are laid out in a design space that is always 1080 wide. */
  width: number;
  height: number;
  /** output pixels / design pixels */
  scale: number;
  fps: number;
  frames: number;
  duration: number;
  theme: Theme;
  clips: ResolvedClip[];
  media: ResolvedMedia[];
  punches: { at: number; amount: number; hold: number }[];
  layers: ResolvedLayer[];
  words: OutputWord[];
  cues: SoundCue[];
  audio: { voice: number; music?: { path: string; volume: number; from: number; duck: boolean; fadeIn: number; fadeOut: number }; loudness: number; truePeak: number };
}

export interface ResolveResult { video: ResolvedVideo; problems: Problem[]; /** Scene ids left out because they had errors. */ dropped: string[] }

// ───────────────────────────── Source probing ─────────────────────────────

export interface ProbeInfo { duration: number; width: number; height: number; fps: number; hasAudio: boolean; hasVideo: boolean; hdr: boolean; rotation: number; /** A picture, not a video. */ still: boolean }

// ───────────────────────────── Models ─────────────────────────────

/** Any model that can return JSON. Fleece never talks to a provider except through this. */
export interface ModelRequest {
  /** Which call this is: "plan", "repair", "pick", "tighten" or "review". */
  step: string;
  system: string;
  text: string;
  images?: { path: string; mediaType: "image/jpeg" | "image/png" }[];
  /** JSON Schema of the answer. */
  schema: Record<string, unknown>;
}
export interface ModelReply { json: unknown; usage?: { inputTokens: number; outputTokens: number; costUsd?: number } }
/** Aborting the signal should end the call. */
export type Model = (request: ModelRequest, signal?: AbortSignal) => Promise<ModelReply>;
