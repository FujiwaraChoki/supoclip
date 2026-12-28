import type { OutputWord, ProbeInfo, Project } from "../types.ts";
import { createTimeline, type Timeline } from "../project/index.ts";

/**
 * The project's timeline without opening any file. The director works from words and clip times,
 * so a source nobody probed is taken to be as long as the project says it is.
 */
export function timelineOf(project: Project, probes: Record<string, ProbeInfo> = {}): Timeline {
  const known = { ...probes };
  for (const [name, source] of Object.entries(project.sources)) {
    const clipEnds = project.clips.filter((c) => (c.source ?? "main") === name).map((c) => Number.parseFloat(String(c.to)) || 0);
    const duration = Math.max(source.words?.at(-1)?.end ?? 0, source.shots?.at(-1)?.end ?? 0, ...clipEnds) + 0.5;
    known[source.path] ??= { duration, width: 1920, height: 1080, fps: 30, hasAudio: true, hasVideo: true, hdr: false, rotation: 0, still: false };
  }
  return createTimeline(project, known, Infinity);
}

/** Every moment the picture jumps on the finished video: between clips, and at the shots inside them. */
export function pictureCuts(timeline: Timeline, project: Project): number[] {
  const inside = Object.entries(project.sources).flatMap(([name, source]) => (source.shots ?? []).slice(1).flatMap((shot) => timeline.toOutput(name, shot.start)));
  return [...new Set([...timeline.cuts, ...inside])].sort((a, b) => a - b);
}

/** "@w12", or plain seconds for the second use of a word that is in the video twice. */
export function refTo(word: OutputWord, words: OutputWord[]): string {
  return words.find((w) => w.ref === word.ref) === word ? word.ref : `${word.start.toFixed(2)}s`;
}
