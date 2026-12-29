import type { Mood } from "@/lib/style-learning";

/** What is said about one clip. */
export type Remark = { clip: string; text: string; mood: Mood };

const WEIGHT: Record<Mood, number> = { found: 2, odd: 1, look: 0 };

/**
 * Notes come in bursts, and are said one at a time. When more than `room` wait, only the ones that matter most are
 * said (a style that was found, then the newest) and the other clips go to their places without a word.
 */
export function nextRemark(waiting: readonly Remark[], room: number): { say: Remark | null; quiet: Remark[]; rest: Remark[] } {
  if (waiting.length <= room) return { say: waiting[0] ?? null, quiet: [], rest: waiting.slice(1) };
  const kept = new Set(waiting
    .map((remark, index) => ({ remark, index }))
    .sort((a, b) => WEIGHT[b.remark.mood] - WEIGHT[a.remark.mood] || b.index - a.index)
    .slice(0, room).map(({ remark }) => remark));
  const [say = null, ...rest] = waiting.filter((remark) => kept.has(remark));
  return { say, quiet: waiting.filter((remark) => !kept.has(remark)), rest };
}
