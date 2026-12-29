/** Building blocks for the synthesiser. Everything is a function of time or of a seed, so a sound is the same on every run. */
export const RATE = 48_000;
export type Signal = Float64Array;
/** A value that may change over time (seconds). */
export type Curve = number | ((t: number) => number);

const TWO_PI = 2 * Math.PI;
const INV_RATE = 1 / RATE;
const NYQUIST_SAFE = RATE * 0.45;
export const samples = (seconds: number): number => Math.round(seconds * RATE);

export function render(seconds: number, value: (t: number) => number): Signal {
  const n = samples(seconds);
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) out[i] = value(i * INV_RATE);
  return out;
}

/** White noise from a seed (mulberry32). */
export function noise(seconds: number, seed: number): Signal {
  const n = samples(seconds);
  const out = new Float64Array(n);
  let state = seed * 0x9e3779b9;
  const scale = 1 / 2 ** 31;
  for (let i = 0; i < n; i++) {
    state = (state + 0x6d2b79f5) | 0;
    let x = Math.imul(state ^ (state >>> 15), 1 | state);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    out[i] = ((x ^ (x >>> 14)) >>> 0) * scale - 1;
  }
  return out;
}

/** Sine whose pitch may glide. The phase is summed up, so glides never click. */
export function sine(seconds: number, hertz: Curve, phase = 0): Signal {
  const n = samples(seconds);
  const out = new Float64Array(n);
  if (typeof hertz === "number") {
    const step = TWO_PI * hertz * INV_RATE;
    const c = Math.cos(step), s = Math.sin(step);
    const phi0 = TWO_PI * phase;
    let re = Math.cos(phi0), im = Math.sin(phi0);
    for (let i = 0; i < n; i++) {
      out[i] = im;
      const nextRe = re * c - im * s;
      im = re * s + im * c;
      re = nextRe;
    }
    return out;
  }
  let turns = phase;
  for (let i = 0; i < n; i++) {
    out[i] = Math.sin(TWO_PI * turns);
    turns += hertz(i * INV_RATE) * INV_RATE;
  }
  return out;
}

/** Sawtooth from sines, each left out before it would fold back at half the sample rate. */
export function saw(seconds: number, hertz: Curve, harmonics: number): Signal {
  const n = samples(seconds);
  const out = new Float64Array(n);
  const fixed = typeof hertz === "number";
  const fixedMaxK = fixed ? Math.min(harmonics, Math.ceil(NYQUIST_SAFE / hertz) - 1) : 0;
  let turns = 0;
  for (let i = 0; i < n; i++) {
    const f = fixed ? hertz : hertz(i * INV_RATE);
    const maxK = fixed ? fixedMaxK : Math.min(harmonics, Math.ceil(NYQUIST_SAFE / f) - 1);
    if (maxK >= 1) {
      const theta = TWO_PI * turns;
      const twoC = 2 * Math.cos(theta);
      let sp = 0;
      let sc = Math.sin(theta);
      let value = sc;
      for (let k = 2; k <= maxK; k++) {
        const sn = twoC * sc - sp;
        sp = sc;
        sc = sn;
        value += sn / k;
      }
      out[i] = value * 0.6;
    }
    turns += f * INV_RATE;
  }
  return out;
}

/** Second-order state variable filter. The cutoff may move while it runs. */
export function filter(input: Signal, kind: "low" | "band" | "high", hertz: Curve, q = 0.7): Signal {
  const n = input.length;
  const out = new Float64Array(n);
  const k = 1 / q;
  let s1 = 0, s2 = 0;
  if (typeof hertz === "number") {
    const g = Math.tan((Math.PI * Math.min(hertz, NYQUIST_SAFE)) * INV_RATE);
    const invD = 1 / (1 + g * (g + k));
    if (kind === "low") {
      for (let i = 0; i < n; i++) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) * invD;
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = v2;
      }
    } else if (kind === "band") {
      for (let i = 0; i < n; i++) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) * invD;
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = k * v1;
      }
    } else {
      for (let i = 0; i < n; i++) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) * invD;
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = x - k * v1 - v2;
      }
    }
    return out;
  }
  const piOverRate = Math.PI * INV_RATE;
  // Smooth modulation curves move slowly relative to 48 kHz: sample cutoff every 8 samples (0.167 ms) and interpolate g.
  const STRIDE = 8;
  const invStride = 1 / STRIDE;
  const evalG = (idx: number): number => {
    const f = hertz(idx * INV_RATE);
    return Math.tan(piOverRate * (f < NYQUIST_SAFE ? f : NYQUIST_SAFE));
  };
  let gCur = n > 0 ? evalG(0) : 0;
  for (let block = 0; block < n; block += STRIDE) {
    const end = Math.min(n, block + STRIDE);
    const gNext = end < n ? evalG(end) : gCur;
    const dg = (gNext - gCur) * invStride;
    let g = gCur;
    if (kind === "low") {
      for (let i = block; i < end; i++, g += dg) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) / (1 + g * (g + k));
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = v2;
      }
    } else if (kind === "band") {
      for (let i = block; i < end; i++, g += dg) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) / (1 + g * (g + k));
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = k * v1;
      }
    } else {
      for (let i = block; i < end; i++, g += dg) {
        const x = input[i]!;
        const v1 = (s1 + g * (x - s2)) / (1 + g * (g + k));
        const v2 = s2 + g * v1;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        out[i] = x - k * v1 - v2;
      }
    }
    gCur = gNext;
  }
  return out;
}

/** Struck and dying away: `attack` seconds in, then down by 60 dB over `decay` seconds. */
export const strike = (attack: number, decay: number) => {
  const halfPiOverAttack = (Math.PI / 2) / attack;
  const decayRate = (-3 * Math.LN10) / decay;
  return (t: number): number => {
    if (t < attack) { const s = Math.sin(halfPiOverAttack * t); return s * s; }
    return Math.exp(decayRate * (t - attack));
  };
};

/** Swells to `peak` (seconds) and falls to nothing at `end`. */
export const swell = (peak: number, end: number, sharp = 2) => (t: number): number =>
  t >= end ? 0 : Math.sin((Math.PI / 2) * (t < peak ? t / peak : (end - t) / (end - peak))) ** sharp;

export const glide = (from: number, to: number, seconds: number) => {
  const diff = from - to;
  const rate = -4 / seconds;
  return (t: number): number => to + diff * Math.exp(rate * t);
};
export const sweep = (from: number, to: number, seconds: number) => {
  const lnRatio = Math.log(to / from);
  const invSec = 1 / seconds;
  return (t: number): number => from * Math.exp(lnRatio * Math.min(1, t * invSec));
};

export function shape(input: Signal, gain: Curve): Signal {
  const n = input.length;
  const out = new Float64Array(n);
  if (typeof gain === "number") {
    for (let i = 0; i < n; i++) out[i] = input[i]! * gain;
  } else {
    for (let i = 0; i < n; i++) out[i] = input[i]! * gain(i * INV_RATE);
  }
  return out;
}

/** Rounds off peaks and adds the harmonics that let small phone speakers suggest a low note. */
export function drive(input: Signal, amount: number): Signal {
  const n = input.length;
  const out = new Float64Array(n);
  const invNorm = 1 / Math.tanh(amount);
  for (let i = 0; i < n; i++) out[i] = Math.tanh(input[i]! * amount) * invNorm;
  return out;
}

export interface Stereo { left: Signal; right: Signal }
export interface Layer { signal: Signal; at?: number; gain?: number; /** -1 left, 1 right. */ pan?: Curve }

/** Adds layers together with constant-power panning. */
export function mixdown(seconds: number, layers: Layer[]): Stereo {
  const len = samples(seconds);
  const left = new Float64Array(len);
  const right = new Float64Array(len);
  for (const { signal, at: start = 0, gain = 1, pan = 0 } of layers) {
    const offset = samples(start);
    const limit = Math.min(signal.length, len - offset);
    if (limit <= 0) continue;
    if (typeof pan === "number") {
      const angle = ((pan + 1) * Math.PI) / 4;
      const gL = gain * Math.cos(angle) * Math.SQRT2;
      const gR = gain * Math.sin(angle) * Math.SQRT2;
      for (let i = 0; i < limit; i++) {
        const s = signal[i]!;
        left[i + offset]! += s * gL;
        right[i + offset]! += s * gR;
      }
    } else {
      const scale = gain * Math.SQRT2;
      for (let i = 0; i < limit; i++) {
        const angle = ((pan(i * INV_RATE) + 1) * Math.PI) / 4;
        const s = signal[i]! * scale;
        left[i + offset]! += s * Math.cos(angle);
        right[i + offset]! += s * Math.sin(angle);
      }
    }
  }
  return { left, right };
}

/** A small, soft room: four echoing lines per side that feed each other, darker with every pass. */
export function room(dry: Stereo, wet: number, decay: number): Stereo {
  const n = dry.left.length;
  const mono = new Float64Array(n);
  for (let i = 0; i < n; i++) mono[i] = (dry.left[i]! + dry.right[i]!) * 0.5;
  const runLines = (lengths: readonly [number, number, number, number], target: Signal, source: Signal): Signal => {
    const l0 = samples(lengths[0] / 1000), l1 = samples(lengths[1] / 1000), l2 = samples(lengths[2] / 1000), l3 = samples(lengths[3] / 1000);
    const b0 = new Float64Array(l0), b1 = new Float64Array(l1), b2 = new Float64Array(l2), b3 = new Float64Array(l3);
    const g0 = 10 ** ((-3 * lengths[0]) / 1000 / decay);
    const g1 = 10 ** ((-3 * lengths[1]) / 1000 / decay);
    const g2 = 10 ** ((-3 * lengths[2]) / 1000 / decay);
    const g3 = 10 ** ((-3 * lengths[3]) / 1000 / decay);
    let d0 = 0, d1 = 0, d2 = 0, d3 = 0;
    let p0 = 0, p1 = 0, p2 = 0, p3 = 0;
    const out = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const x = source[i]!;
      d0 += 0.45 * (b0[p0]! - d0);
      d1 += 0.45 * (b1[p1]! - d1);
      d2 += 0.45 * (b2[p2]! - d2);
      d3 += 0.45 * (b3[p3]! - d3);
      const shared = (d0 + d1 + d2 + d3) * 0.5;
      b0[p0] = x + (d0 - shared) * g0;
      b1[p1] = x + (d1 - shared) * g1;
      b2[p2] = x + (d2 - shared) * g2;
      b3[p3] = x + (d3 - shared) * g3;
      if (++p0 === l0) p0 = 0;
      if (++p1 === l1) p1 = 0;
      if (++p2 === l2) p2 = 0;
      if (++p3 === l3) p3 = 0;
      out[i] = target[i]! + (d0 - d1 + d2 - d3) * wet;
    }
    return out;
  };
  return {
    left: runLines([11.3, 17.9, 23.7, 31.1], dry.left, mono),
    right: runLines([12.7, 16.3, 25.9, 29.3], dry.right, mono),
  };
}

/** Removes DC and rumble, fades the last moments and sets the peak level. */
export function finish(sound: Stereo, peakDb: number, fade = 0.02): Stereo {
  const left = filter(sound.left, "high", 25);
  const right = filter(sound.right, "high", 25);
  const n = left.length;
  const fadeStart = Math.max(0, Math.floor((n * INV_RATE - fade) * RATE));
  const invFade = 1 / (fade * RATE);
  for (let i = fadeStart; i < n; i++) {
    const f = Math.min(1, (n - i) * invFade);
    left[i] = left[i]! * f;
    right[i] = right[i]! * f;
  }
  let peak = 0;
  for (let i = 0; i < n; i++) {
    const al = Math.abs(left[i]!);
    const ar = Math.abs(right[i]!);
    if (al > peak) peak = al;
    if (ar > peak) peak = ar;
  }
  const gain = 10 ** (peakDb / 20) / peak;
  for (let i = 0; i < n; i++) {
    left[i] = left[i]! * gain;
    right[i] = right[i]! * gain;
  }
  return { left, right };
}
