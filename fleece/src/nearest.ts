/** Reusable DP rows for synchronous `boundedDistance` calls. */
let buf0 = new Int32Array(256);
let buf1 = new Int32Array(256);
let buf2 = new Int32Array(256);

interface Candidate { raw: string; lower: string }

/** Precomputes lowercase forms for repeated `nearest` lookups against the same candidates. */
export function prepareNearest(names: Iterable<string>): (name: string) => string | undefined {
  const prepared: Candidate[] = [];
  for (const raw of names) prepared.push({ raw, lower: raw.toLowerCase() });
  return (name: string): string | undefined => findNearest(name, prepared);
}

/** The name that was probably meant, or undefined when nothing is close enough to be a typing mistake. */
export function nearest(name: string, names: Iterable<string>): string | undefined {
  return findNearest(name, names);
}

function findNearest(name: string, names: Iterable<string | Candidate>): string | undefined {
  if (name.length > 60) return undefined;
  const wanted = name.toLowerCase();
  const wantedLen = wanted.length;
  const minPossible = wantedLen > 2 ? 1 : 0;

  let best: string | undefined;
  let bestDistance = Infinity;
  for (const entry of names) {
    const raw = typeof entry === "string" ? entry : entry.raw;
    const other = typeof entry === "string" ? entry.toLowerCase() : entry.lower;
    const otherLen = other.length;
    if (wantedLen > 2 && otherLen > 2 && (otherLen >= wantedLen ? other.startsWith(wanted) : wanted.startsWith(other))) return raw;
    const allowed = Math.floor(Math.max(1, Math.max(wantedLen, otherLen) * 0.4));
    const limit = bestDistance <= allowed ? bestDistance - 1 : allowed;
    if (Math.abs(wantedLen - otherLen) > limit) continue;
    if (limit === 0) {
      if (wanted === other) return raw;
      continue;
    }
    const far = boundedDistance(wanted, other, limit);
    if (far <= limit) {
      best = raw;
      bestDistance = far;
      if (bestDistance === minPossible) return best;
    }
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

/** Letters to add, drop, change or swap with their neighbour, bounded by `limit`. Returns > limit when farther. */
function boundedDistance(a: string, b: string, limit: number): number {
  let start = 0;
  let aEnd = a.length;
  let bEnd = b.length;
  while (start < aEnd && start < bEnd && a.charCodeAt(start) === b.charCodeAt(start)) start++;
  while (aEnd > start && bEnd > start && a.charCodeAt(aEnd - 1) === b.charCodeAt(bEnd - 1)) {
    aEnd--;
    bEnd--;
  }
  const m = aEnd - start;
  const n = bEnd - start;
  if (m === 0) return n;
  if (n === 0) return m;
  if (limit === 0) return 1;
  const diff = n - m;
  if (diff > limit || -diff > limit) return limit + 1;

  if (n + 2 > buf0.length) {
    const size = Math.max(n + 2, buf0.length * 2);
    buf0 = new Int32Array(size);
    buf1 = new Int32Array(size);
    buf2 = new Int32Array(size);
  }
  let before = buf0;
  let row = buf1;
  let next = buf2;

  const left = (limit - diff) >> 1;
  const right = (limit + diff) >> 1;
  const inf = limit + 1;

  const initHi = Math.min(n, right);
  for (let j = 0; j <= initHi; j++) row[j] = j;
  if (initHi < n) row[initHi + 1] = inf;

  let prevA = 0;
  for (let i = 1; i <= m; i++) {
    const ai = a.charCodeAt(start + i - 1);
    const jLo = i > left ? i - left : 1;
    const jHi = Math.min(n, i + right);
    next[jLo - 1] = i <= left ? i : inf;
    let rowMin = i <= left ? i : inf;

    let prevB = jLo > 1 ? b.charCodeAt(start + jLo - 2) : 0;
    for (let j = jLo; j <= jHi; j++) {
      const bj = b.charCodeAt(start + j - 1);
      let v = Math.min(row[j]! + 1, next[j - 1]! + 1, row[j - 1]! + (ai === bj ? 0 : 1));
      if (i > 1 && j > 1 && ai === prevB && prevA === bj && before[j - 2]! + 1 < v) v = before[j - 2]! + 1;
      next[j] = v;
      if (v < rowMin) rowMin = v;
      prevB = bj;
    }
    if (jHi < n) next[jHi + 1] = inf;
    if (rowMin > limit) return inf;

    prevA = ai;
    const tmp = before;
    before = row;
    row = next;
    next = tmp;
  }
  return row[n]!;
}
