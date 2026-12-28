import { oneEmoji } from "../template/index.ts";
import type { SoundItem, SoundName } from "../types.ts";
import { isLight, type Timeline } from "../project/index.ts";
import { refTo } from "./spoken.ts";

/** What the model may add besides scenes, the way clip editors do: photos of what is talked about, emojis in the captions, sounds on words. */
export interface Extras { pictures?: boolean | undefined; /** The footage is one picture that never changes, such as the cover of a podcast. */ still?: boolean | undefined; /** How many numbered moments of the same recording the model can choose from. */ recording?: number | undefined; /** Moments that somebody chose already: they lie over a view that does not show what is said. The model is not asked for pictures then. */ beside?: Pick<DraftPicture, "start_word" | "end_word" | "shows" | "moments">[] | undefined; emojis?: boolean | undefined; sounds?: boolean | undefined }

/** A photo the video wants. Whoever runs the engine looks for it, and `pickPictures` chooses among what was found. */
export interface PictureWish {
  id: string;
  /** Times for a `media` item, tied to words. */
  start: string;
  end: string;
  /** The same in seconds of the finished video. */
  from: number;
  to: number;
  /** What the photo has to show. */
  shows: string;
  /** Only the real person, place, product or event will do, and not something like it. */
  named: boolean;
  /** Searches for a photo library, the best one first. */
  search: string[];
  /** English Wikipedia articles about it, the most exact first. */
  articles: string[];
  /** What is said meanwhile. */
  said: string;
  /** Numbers of the moments of the recording that show it, when the model was shown any. */
  moments: number[];
}

export interface DraftPicture { start_word: number; end_word: number; /** The word that names the thing. Without one, it only stands for an idea. */ names_word?: number; shows: string; named: boolean; search: string[]; articles: string[]; moments: number[] }
export interface DraftExtras { /** One of the keys of `ROOM`. */ footage: string; pictures: DraftPicture[]; emojis: { word: number; emoji: string }[]; sounds: { word: number; sound: string }[] }

/** Sounds that mean something. Swooshes come with the pictures, and the title brings its own hit. */
export const CUES = { impact: 0.6, cash: 0.7, buzz: 0.7, ding: 0.7, sparkle: 0.6, riser: 0.5 } satisfies Partial<Record<SoundName, number>>;

/** The first look belongs to whoever speaks. */
export const FACE_FIRST = 0.9;
/** Shorter than this, nobody knows what it was; longer, and it is a slide show. */
const SHORTEST = 0.75, LONGEST = 2.4;
/** Pictures closer than this follow each other without a flash of the speaker in between. */
const JOINED = 0.7;
/** The last words belong to the speaker, too. */
const FACE_LAST = 0.6;
/** A picture that comes this early in a video of one still cover may as well open it. */
const COVER_FIRST = 2.6;
/** Pictures without a break. Then the speaker is back for a moment, or it is no longer their video. */
const RUN = 6.5, BREATH = 1;
/** The share counts from the start, with so many seconds in advance. Otherwise the first half gets everything. */
const ADVANCE = 4;
/** What the footage shows by itself decides how much room there is for other pictures: seconds of video for each, and the share they may cover. Where people talk with each other, their faces are the video. */
export const ROOM: Record<string, { every: number; covered: number }> = {
  talking: { every: 3, covered: 0.45 }, conversation: { every: 12, covered: 0.12 }, showing: { every: 10, covered: 0.15 }, action: { every: 14, covered: 0.1 },
  // A voice goes through things that are not in view, and the same recording shows them at another moment.
  beside: { every: 2.2, covered: 0.85 },
  // Nothing moves and nobody is seen: what is talked about is the only thing there is to look at.
  still: { every: 2.4, covered: 0.88 },
};
/** Footage that cuts more often than this, in seconds, was edited already. Strangers from a library in between only confuse. */
const EDITED = 3.6;
/** The kind of footage, whatever the model calls it: what cuts all the time is not somebody who only talks. */
export const kindOf = (footage: string, duration: number, cuts: number): string =>
  (duration / (cuts + 1) < EDITED && footage !== "action" && footage !== "beside" ? "showing" : footage);
const APART = { emoji: 6, sound: 5 };

export const pictureLimit = (duration: number, footage = "talking"): number => Math.max(1, Math.round(duration / (ROOM[footage] ?? ROOM.talking!).every));

/** Whether a library may be asked: for what has a name, or for a thing that is said there, and not where the footage has its own pictures. */
const fromLibrary = ({ named, names_word, start_word, end_word }: DraftPicture, footage: string, words: Timeline["words"]): boolean => {
  if (named || footage === "still") return true;
  if (footage === "showing" || footage === "action" || footage === "beside") return false;
  return names_word === undefined || (words[names_word] !== undefined && !isLight(words[names_word].text) && names_word >= start_word - 2 && names_word <= end_word + 2);
};

/** Puts the pictures in order and gives each one the time it needs, clear of the scenes. What does not fit is left out. */
export function toWishes(drafts: DraftPicture[], { words, duration }: Timeline, taken: { start: number; end: number }[], footage = "talking", earliest = FACE_FIRST, chosen = false): PictureWish[] {
  // Somebody looked at every one of them, and there is nobody to come back to.
  const wishes: PictureWish[] = [], most = chosen ? Infinity : pictureLimit(duration, footage), room = chosen ? Infinity : (ROOM[footage] ?? ROOM.talking!).covered * duration;
  // What is in view while a voice tells of other things is not worth coming back to between two of them.
  const quiet = footage === "beside" || footage === "still", longest = quiet ? 3.4 : LONGEST, joined = quiet ? 1.6 : JOINED;
  let covered = 0, run = 0;
  const wanted = drafts.filter((d) => words[d.start_word] && words[d.end_word] && d.end_word >= d.start_word && d.shows && (d.moments.length > 0 || (d.search.length > 0 && footage !== "beside" && fromLibrary(d, footage, words)))).sort((a, b) => a.start_word - b.start_word);
  for (const [i, { start_word, end_word, shows, named, search, articles, moments }] of wanted.entries()) {
    const first = words[start_word]!, last = words[end_word]!, before = wishes.at(-1);
    let from = first.start;
    if (before && from - before.to < joined) {
      if (from - before.from >= SHORTEST) {
        // The one before stays until this one, unless that makes a slide show of it.
        covered += from - before.to;
        before.to = from;
      } else from = before.to;
      if (footage !== "still" && footage !== "beside" && from - run > RUN) from = before.to + BREATH;
    }
    const next = wanted[i + 1], limit = Math.min(chosen ? duration : duration - FACE_LAST, from + longest, ...taken.filter((t) => t.end > from).map((t) => t.start - 0.2), next ? Math.max(words[next.start_word]!.start, from) : Infinity);
    // It goes with the words: a cut a moment after the last one, or on the next word when that follows at once.
    const after = words[end_word + 1], until = after && after.start - last.end < 0.35 ? after.start : last.end + 0.1;
    const to = Math.min(limit, from + longest, Math.max(until, from + SHORTEST + 0.15));
    // A thought that begins under the headline can still have its picture when that is gone.
    if (from < earliest && last.end - earliest >= SHORTEST) from = earliest;
    if (from < earliest || to - from < SHORTEST || wishes.length >= most || (!chosen && covered + to - from > Math.min(room, room * from / duration + ADVANCE))) continue;
    if (!before || from - before.to > 0.01) run = from;
    covered += to - from;
    wishes.push({ id: "", start: "", end: "", from, to, shows, named, ...(footage !== "beside" && fromLibrary(wanted[i]!, footage, words) ? { search: search.slice(0, 3), articles: articles.slice(0, 2) } : { search: [], articles: [] }), moments: moments.slice(0, 4), said: words.slice(start_word, end_word + 1).map((w) => w.text).join(" ") });
  }
  // A cover that stands there while the first sentence begins is what people swipe away.
  if (footage === "still" && earliest === 0 && wishes[0] && wishes[0].from <= COVER_FIRST) wishes[0].from = 0;
  return wishes.map((wish, i) => ({ ...wish, id: `photo${i + 1}`, start: tied(wish.from, words), end: tied(wish.to, words) }));
}

/** A moment as an offset from the word that is closest to it. */
function tied(seconds: number, words: Timeline["words"]): string {
  const word = words.reduce((best, w) => (Math.abs(w.start - seconds) < Math.abs(best.start - seconds) ? w : best));
  const ref = refTo(word, words), offset = Math.round((seconds - word.start) * 100) / 100;
  return !ref.startsWith("@") ? `${seconds.toFixed(2)}s` : offset === 0 ? ref : `${ref} ${offset < 0 ? "-" : "+"}${Math.abs(offset)}s`;
}

export function toEmojis(drafts: DraftExtras["emojis"], { words }: Timeline): Record<string, string> {
  const emojis: Record<string, string> = {}, used = new Map<string, number>();
  let last = -Infinity;
  for (const { word, emoji } of [...drafts].sort((a, b) => a.word - b.word)) {
    const said = words[word], shown = oneEmoji(emoji);
    if (!said || !shown || said.start - last < APART.emoji || said.start - (used.get(shown) ?? -Infinity) < 15) continue;
    emojis[said.ref] = shown;
    used.set(shown, last = said.start);
  }
  return emojis;
}

export function toSounds(drafts: DraftExtras["sounds"], { words }: Timeline): SoundItem[] {
  const sounds: SoundItem[] = [];
  let last = -Infinity;
  for (const { word, sound } of [...drafts].sort((a, b) => a.word - b.word)) {
    const said = words[word], volume = Object.hasOwn(CUES, sound) ? CUES[sound as keyof typeof CUES] : undefined;
    if (!said || volume === undefined || said.start < 1 || said.start - last < APART.sound) continue;
    // A riser builds up to its word; everything else is struck on it.
    const ref = refTo(said, words);
    if (sound === "riser" && said.start < 1.6) continue;
    sounds.push({ sound, at: sound === "riser" ? (ref.startsWith("@") ? `${ref} -1.42s` : `${(said.start - 1.42).toFixed(2)}s`) : ref, volume });
    last = said.start;
  }
  return sounds;
}
