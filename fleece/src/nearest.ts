/** The name that was probably meant, or undefined when nothing is close enough to be a typing mistake. */
export function nearest(name: string, names: Iterable<string>): string | undefined {
  if (name.length > 60) return undefined;
  const wanted = name.toLowerCase();
  let best: string | undefined, bestDistance = Infinity;
  for (const candidate of names) {
    const other = candidate.toLowerCase();
    const shortened = wanted.length > 2 && other.length > 2 && (other.startsWith(wanted) || wanted.startsWith(other));
    const far = shortened ? 1 : distance(wanted, other);
    if (far < bestDistance && far <= Math.max(1, Math.max(wanted.length, other.length) * 0.4)) [best, bestDistance] = [candidate, far];
  }
  return best;
}

/** "Use X." when there is a near match, otherwise the list of choices. */
export function suggest(name: string, candidates: Iterable<string>, what = "one of"): string {
  const list = [...candidates];
  const match = nearest(name, list);
  if (match !== undefined) return `Use "${match}".`;
  return list.length ? `Use ${what}: ${list.join(", ")}.` : "Remove it.";
}

/** Letters to add, drop, change or swap with their neighbour. */
function distance(a: string, b: string): number {
  let before: number[] = [], row = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) {
      const swapped = i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1] ? before[j - 2]! + 1 : Infinity;
      next.push(Math.min(row[j]! + 1, next[j - 1]! + 1, row[j - 1]! + (a[i - 1] === b[j - 1] ? 0 : 1), swapped));
    }
    [before, row] = [row, next];
  }
  return row[b.length]!;
}
