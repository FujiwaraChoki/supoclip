/** Reusable DP rows and char-frequency scratch buffers for synchronous inner loops. */
let buf0 = new Int32Array(256);
let buf1 = new Int32Array(256);
let buf2 = new Int32Array(256);
const stamp = new Int32Array(128);
const rem = new Int32Array(128);
let gen = 0;

interface PreparedCandidate {
  raw: string;
  lower: string;
  first: number;
}

/** Precomputes lowercase forms for repeated `nearest` lookups against the same candidates. */
export function prepareNearest(names: Iterable<string>): (name: string) => string | undefined {
  const list: PreparedCandidate[] = [];
  for (const raw of names) {
    const lower = raw.toLowerCase();
    list.push({ raw, lower, first: lower.length > 0 ? lower.charCodeAt(0) : -1 });
  }
  return (name: string): string | undefined => nearestPrepared(name, list);
}

/** The name that was probably meant, or undefined when nothing is close enough to be a typing mistake. */
export function nearest(name: string, names: Iterable<string>): string | undefined {
  if (name.length > 60) return undefined;
  const wanted = name.toLowerCase();
  const wantedLen = wanted.length;
  const wantedFirst = wantedLen > 0 ? wanted.charCodeAt(0) : -1;
  const minPossible = wantedLen > 2 ? 1 : 0;
  const { counts, nonAscii } = countChars(wanted);

  let best: string | undefined;
  let bestDistance = Infinity;
  for (const candidate of names) {
    const other = candidate.toLowerCase();
    const otherLen = other.length;
    if (wantedLen > 2 && otherLen > 2 && other.charCodeAt(0) === wantedFirst) {
      if (otherLen >= wantedLen ? other.startsWith(wanted) : wanted.startsWith(other)) return candidate;
    }
    const maxLen = wantedLen >= otherLen ? wantedLen : otherLen;
    const allowed = Math.floor(Math.max(1, maxLen * 0.4));
    const limit = bestDistance <= allowed ? bestDistance - 1 : allowed;
    const diff = wantedLen >= otherLen ? wantedLen - otherLen : otherLen - wantedLen;
    if (diff > limit) continue;
    if (limit === 0) {
      if (wanted === other) return candidate;
      continue;
    }
    if (!passesCharBound(other, otherLen, maxLen, limit, counts, nonAscii)) continue;
    const far = boundedDistance(wanted, other, limit);
    if (far <= limit) {
      best = candidate;
      bestDistance = far;
      if (bestDistance === minPossible) return best;
    }
  }
  return best;
}

function nearestPrepared(name: string, candidates: PreparedCandidate[]): string | undefined {
  if (name.length > 60) return undefined;
  const wanted = name.toLowerCase();
  const wantedLen = wanted.length;
  const wantedFirst = wantedLen > 0 ? wanted.charCodeAt(0) : -1;
  const minPossible = wantedLen > 2 ? 1 : 0;
  const { counts, nonAscii } = countChars(wanted);

  let best: string | undefined;
  let bestDistance = Infinity;
  for (let i = 0; i < candidates.length; i++) {
    const entry = candidates[i]!;
    const other = entry.lower;
    const otherLen = other.length;
    if (wantedLen > 2 && otherLen > 2 && entry.first === wantedFirst) {
      if (otherLen >= wantedLen ? other.startsWith(wanted) : wanted.startsWith(other)) return entry.raw;
    }
    const maxLen = wantedLen >= otherLen ? wantedLen : otherLen;
    const allowed = Math.floor(Math.max(1, maxLen * 0.4));
    const limit = bestDistance <= allowed ? bestDistance - 1 : allowed;
    const diff = wantedLen >= otherLen ? wantedLen - otherLen : otherLen - wantedLen;
    if (diff > limit) continue;
    if (limit === 0) {
      if (wanted === other) return entry.raw;
      continue;
    }
    if (!passesCharBound(other, otherLen, maxLen, limit, counts, nonAscii)) continue;
    const far = boundedDistance(wanted, other, limit);
    if (far <= limit) {
      best = entry.raw;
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

function countChars(text: string): { counts: Uint16Array; nonAscii: number } {
  const counts = new Uint16Array(128);
  let nonAscii = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    if (c < 128) counts[c]!++;
    else nonAscii++;
  }
  return { counts, nonAscii };
}

/** Exact multiset lower bound: max(|a|, |b|) - sum_c min(cnt_a(c), cnt_b(c)) <= OSA distance(a, b). */
function passesCharBound(other: string, otherLen: number, maxLen: number, limit: number, counts: Uint16Array, nonAsciiWanted: number): boolean {
  if (++gen === 0x7fffffff) {
    stamp.fill(0);
    gen = 1;
  }
  let missBudget = limit - (maxLen - otherLen);
  let nonAsciiRem = nonAsciiWanted;
  for (let j = 0; j < otherLen; j++) {
    const c = other.charCodeAt(j);
    if (c < 128) {
      if (stamp[c] !== gen) {
        stamp[c] = gen;
        rem[c] = counts[c]!;
      }
      if (rem[c]! > 0) rem[c]!--;
      else if (--missBudget < 0) return false;
    } else if (nonAsciiRem > 0) {
      nonAsciiRem--;
    } else if (--missBudget < 0) {
      return false;
    }
  }
  return true;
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

  const initHi = right < n ? right : n;
  for (let j = 0; j <= initHi; j++) row[j] = j;
  if (initHi < n) row[initHi + 1] = inf;

  let prevA = 0;
  for (let i = 1; i <= m; i++) {
    const ai = a.charCodeAt(start + i - 1);
    const jLo = i > left ? i - left : 1;
    const jHi = i + right < n ? i + right : n;
    next[jLo - 1] = i <= left ? i : inf;
    let rowMin = i <= left ? i : inf;

    let prevB = jLo > 1 ? b.charCodeAt(start + jLo - 2) : 0;
    for (let j = jLo; j <= jHi; j++) {
      const bj = b.charCodeAt(start + j - 1);
      let v = row[j]! + 1;
      const ins = next[j - 1]! + 1;
      if (ins < v) v = ins;
      const sub = row[j - 1]! + (ai === bj ? 0 : 1);
      if (sub < v) v = sub;
      if (i > 1 && j > 1 && ai === prevB && prevA === bj) {
        const swap = before[j - 2]! + 1;
        if (swap < v) v = swap;
      }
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
