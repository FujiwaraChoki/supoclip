import type { LearnedClip, LearningEvent, LearningRun, Mood } from "@/lib/style-learning";

import { readingTime } from "./galaxy/words";
import { nextRemark, type Remark } from "./note-queue";

export type Rect = { x: number; y: number; width: number; height: number };
/** Where one style's clips end up in the finale. `cover` is the clip whose picture they become. */
export type StyleCard = { clips: string[]; cover: string; rect: Rect };

export type Settled = { clip: string; group: number | null; mood: Mood | null };

/** What the show is played on: the galaxy, or nothing at all in the calm version. */
export type Stage = {
  animated: boolean;
  /** Clips that already have their place, then everything gathers. */
  enter(settled: Settled[]): void;
  write(text: string): void;
  /** Bring a clip to the front, or nothing. */
  look(clip: string | null): void;
  /** A clip was looked at: it goes to the ring of its style. Said again when its style turns out to be another. */
  settle(clip: string, group: number | null, mood: Mood | null): void;
  /** It has to be looked at again. */
  release(clip: string): void;
  face(mood: ShowMood): void;
  /** Nothing new for a while. */
  glance(): void;
  rush(): void;
  morph(cards: StyleCard[]): void;
  clear(): void;
  dispose(): void;
};
export type ShowMood = "waiting" | "look" | "found" | "odd" | "sad";

export type ShowWords = {
  start: string; welcome: string; again: string; comparing: string; last: string;
  looking: (clip: number, total: number) => string;
  found: (styles: number) => string;
  failed: (code: LearningRun["error_code"]) => string;
};
export type ShowView = {
  say(text: string, mood: ShowMood): void;
  /** Puts the finished styles on the page, not visible yet, and answers where they are. */
  layOutStyles(): StyleCard[];
  reveal(count: number): void;
  finished(): void;
};

export const CALM: Stage = {
  animated: false, enter() {}, write() {}, look() {}, settle() {}, release() {}, face() {}, glance() {}, rush() {},
  morph() {}, clear() {}, dispose() {},
};

/** Notes that may wait their turn. Past it, the least important ones are left unsaid. */
const ROOM = 4;
const GLANCE_EVERY = 8000;

const isLooked = (clip: LearnedClip) => clip.status === "learned" || clip.status === "failed";

/**
 * Plays a run on a stage: one note at a time, at a pace people can read. It only ever says what the run says.
 * Everything comes from the run, so a page that was away or missed events still gets it right; `hear` adds the order
 * notes came in, and the steps, which aren't stored.
 */
export class LearningShow {
  private waiting: Remark[] = [];
  private step: string | null = null;
  private lastStep: string | null = null;
  /** Clips whose note came in, said or not. */
  private heard = new Set<string>();
  /** The group each clip that found its place was put in. */
  private settled = new Map<string, number | null>();
  /** The clip at the front, null for none, undefined when the last one just went to its place. */
  private front: string | null | undefined = null;
  private said = "";
  private finale = false;
  private news = () => {};
  private timers = new Set<ReturnType<typeof setTimeout>>();

  constructor(private run: LearningRun, private stage: Stage, private words: ShowWords, private view: ShowView) {}

  async play() {
    const known = this.run.clips.filter(isLooked);
    for (const clip of known) {
      this.heard.add(clip.id);
      this.settled.set(clip.id, clip.group);
    }
    this.stage.enter(known.map(({ id, group, mood }) => ({ clip: id, group, mood })));
    this.say(known.length ? this.words.welcome : this.words.start, "waiting");
    await this.pause(known.length ? 1700 : 2300);
    while (await this.turn());
  }

  /** Every wait ends here for good, and the show with it. */
  stop() {
    this.timers.forEach(clearTimeout);
    this.news = () => {};
    document.removeEventListener("visibilitychange", this.shown);
    this.stage.dispose();
  }

  /** Goes on where it is on another stage: the graphics card was lost, or is back. */
  moveTo(stage: Stage) {
    this.stage.dispose();
    this.stage = stage;
    this.stage.enter([...this.settled].map(([clip, group]) => ({ clip, group, mood: this.run.clips.find(({ id }) => id === clip)?.mood ?? null })));
    this.stage.write(this.said);
    this.stage.look(this.front ?? null);
  }

  update(run: LearningRun) {
    this.run = run;
    for (const clip of run.clips) {
      if (isLooked(clip)) {
        if (this.settled.has(clip.id)) {
          if (this.settled.get(clip.id) !== clip.group && !this.finale) this.settle(clip.id, null);
        } else if (clip.note && clip.status === "learned") {
          this.expect({ clip: clip.id, text: clip.note, mood: clip.mood ?? "look" });
        } else {
          this.heard.add(clip.id);
          this.settle(clip.id, clip.status === "failed" ? "odd" : null);
        }
      } else if (this.settled.delete(clip.id)) {
        this.heard.delete(clip.id);
        this.stage.release(clip.id);
      }
    }
    this.news();
  }

  hear(event: LearningEvent) {
    if (event.type === "note") this.expect({ clip: event.clip_id, text: event.text, mood: event.mood });
    if (event.type === "step") this.step = event.text;
    this.news();
  }

  private expect(remark: Remark) {
    if (this.heard.has(remark.clip)) return;
    this.heard.add(remark.clip);
    this.waiting.push(remark);
  }

  /** One thing to say or do. False when the show is over. */
  private async turn(): Promise<boolean> {
    await this.visible();
    const { status } = this.run;
    if (status === "failed") return this.stopHere();
    const { say, quiet, rest } = nextRemark(this.waiting, status === "learning" ? ROOM : 1);
    this.waiting = rest;
    for (const { clip, mood } of quiet) {
      this.settle(clip, mood === "found" ? "look" : mood);
      await this.pause(110);
    }
    if (say) await this.remark(say);
    else if (status === "ready") return this.end();
    else if (this.step) {
      const text = (this.lastStep = this.step);
      this.step = null;
      this.look(null);
      this.say(text, "waiting");
      await this.pause(readingTime(text));
    } else await this.idle();
    return true;
  }

  private async remark({ clip, text, mood }: Remark) {
    if (this.front !== clip) {
      this.look(clip);
      await this.pause(260);
    }
    this.say(text, mood);
    const time = readingTime(text);
    await this.pause(time * 0.62);
    this.settle(clip, mood);
    await this.pause(time * 0.38);
    // Let it stand a little longer when nothing else is waiting to be said.
    if (!this.waiting.length) await this.wait(900);
  }

  private async idle() {
    const left = this.run.clips.filter((clip) => !isLooked(clip));
    const next = left.find((clip) => clip.status === "looking") ?? left[0];
    this.look(next?.id ?? null);
    const total = this.run.clips.length;
    this.say(next ? this.words.looking(total - left.length + 1, total) : (this.lastStep ?? this.words.comparing), "waiting");
    if (!(await this.wait(GLANCE_EVERY))) this.stage.glance();
  }

  /** Learning stopped. The page offers what to do; when it starts again, the show goes on. */
  private async stopHere() {
    for (const { clip } of this.waiting) this.settle(clip, null);
    this.waiting = [];
    this.step = this.lastStep = null;
    this.look(null);
    this.say(this.words.failed(this.run.error_code), "sad");
    while (this.run.status === "failed") await this.wait(60_000);
    if (this.run.status === "learning") {
      this.say(this.words.again, "look");
      await this.pause(1600);
    }
    return true;
  }

  private async end() {
    this.finale = true;
    const count = this.run.styles.length;
    this.look(null);
    if (count && this.stage.animated) {
      this.stage.rush();
      this.say(this.words.last, "found");
      await this.pause(1900);
      this.stage.morph(this.view.layOutStyles());
      await this.pause(1750);
      this.stage.face("found");
      await this.pause(420);
      for (let shown = 1; shown <= count; shown++) {
        this.view.reveal(shown);
        await this.pause(170);
      }
      this.stage.clear();
      await this.pause(400);
    } else {
      this.view.layOutStyles();
      this.view.reveal(count);
    }
    this.say(this.words.found(count), "found");
    this.view.finished();
    return false;
  }

  private look(clip: string | null) {
    if (this.front === clip) return;
    this.front = clip;
    this.stage.look(clip);
  }

  private settle(clip: string, mood: Mood | null) {
    const group = this.run.clips.find(({ id }) => id === clip)?.group ?? null;
    this.settled.set(clip, group);
    if (this.front === clip) this.front = undefined;
    this.stage.settle(clip, group, mood);
  }

  private say(text: string, mood: ShowMood) {
    this.stage.face(mood);
    this.view.say(text, mood);
    if (text !== this.said) this.stage.write(text);
    this.said = text;
  }

  private pause(ms: number) {
    return new Promise<void>((resolve) => {
      const timer = setTimeout(() => {
        this.timers.delete(timer);
        resolve();
      }, ms);
      this.timers.add(timer);
    });
  }

  /** Until something new comes, at most `ms`. True when something came. */
  private async wait(ms: number) {
    let came = false;
    await Promise.race([this.pause(ms), new Promise<void>((resolve) => { this.news = () => { came = true; resolve(); }; })]);
    this.news = () => {};
    return came;
  }

  private shown = () => {};
  /** Nobody is told anything in a tab they can't see: it waits, and catches up when they are back. */
  private async visible() {
    if (!document.hidden) return;
    await new Promise<void>((resolve) => {
      this.shown = () => {
        if (document.hidden) return;
        document.removeEventListener("visibilitychange", this.shown);
        resolve();
      };
      document.addEventListener("visibilitychange", this.shown);
    });
  }
}
