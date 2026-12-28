/** Building blocks for the synthesiser. Everything is a function of time or of a seed, so a sound is the same on every run. */
export const RATE = 48_000;
export type Signal = Float64Array;
/** A value that may change over time (seconds). */
export type Curve = number | ((t: number) => number);

const at = (curve: Curve, t: number): number => (typeof curve === "number" ? curve : curve(t));
export const samples = (seconds: number): number => Math.round(seconds * RATE);

export function render(seconds: number, value: (t: number) => number): Signal {
  return Float64Array.from({ length: samples(seconds) }, (_, i) => value(i / RATE));
}

/** White noise from a seed (mulberry32). */
export function noise(seconds: number, seed: number): Signal {
  let state = seed * 0x9e3779b9;
  return render(seconds, () => {
    state = (state + 0x6d2b79f5) | 0;
    let x = Math.imul(state ^ (state >>> 15), 1 | state);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 2 ** 31 - 1;
  });
}

/** Sine whose pitch may glide. The phase is summed up, so glides never click. */
export function sine(seconds: number, hertz: Curve, phase = 0): Signal {
  let turns = phase;
  return render(seconds, (t) => {
    const value = Math.sin(2 * Math.PI * turns);
    turns += at(hertz, t) / RATE;
    return value;
  });
}

/** Sawtooth from sines, each left out before it would fold back at half the sample rate. */
export function saw(seconds: number, hertz: Curve, harmonics: number): Signal {
  let turns = 0;
  return render(seconds, (t) => {
    const f = at(hertz, t);
    let value = 0;
    for (let k = 1; k <= harmonics && k * f < RATE * 0.45; k++) value += Math.sin(2 * Math.PI * k * turns) / k;
    turns += f / RATE;
    return value * 0.6;
  });
}

/** Second-order state variable filter. The cutoff may move while it runs. */
export function filter(input: Signal, kind: "low" | "band" | "high", hertz: Curve, q = 0.7): Signal {
  let [s1, s2] = [0, 0];
  return input.map((x, i) => {
    const g = Math.tan((Math.PI * Math.min(at(hertz, i / RATE), RATE * 0.45)) / RATE);
    const k = 1 / q;
    const v1 = (s1 + g * (x - s2)) / (1 + g * (g + k));
    const v2 = s2 + g * v1;
    s1 = 2 * v1 - s1;
    s2 = 2 * v2 - s2;
    return kind === "low" ? v2 : kind === "band" ? k * v1 : x - k * v1 - v2;
  });
}

/** Struck and dying away: `attack` seconds in, then down by 60 dB over `decay` seconds. */
export const strike = (attack: number, decay: number) => (t: number): number =>
  t < attack ? Math.sin((Math.PI / 2) * (t / attack)) ** 2 : 10 ** ((-3 * (t - attack)) / decay);

/** Swells to `peak` (seconds) and falls to nothing at `end`. */
export const swell = (peak: number, end: number, sharp = 2) => (t: number): number =>
  t >= end ? 0 : Math.sin((Math.PI / 2) * (t < peak ? t / peak : (end - t) / (end - peak))) ** sharp;

export const glide = (from: number, to: number, seconds: number) => (t: number): number => to + (from - to) * Math.exp((-4 * t) / seconds);
export const sweep = (from: number, to: number, seconds: number) => (t: number): number => from * (to / from) ** Math.min(1, t / seconds);

export const shape = (input: Signal, gain: Curve): Signal => input.map((x, i) => x * at(gain, i / RATE));
/** Rounds off peaks and adds the harmonics that let small phone speakers suggest a low note. */
export const drive = (input: Signal, amount: number): Signal => input.map((x) => Math.tanh(x * amount) / Math.tanh(amount));

export interface Stereo { left: Signal; right: Signal }
export interface Layer { signal: Signal; at?: number; gain?: number; /** -1 left, 1 right. */ pan?: Curve }

/** Adds layers together with constant-power panning. */
export function mixdown(seconds: number, layers: Layer[]): Stereo {
  const out = { left: new Float64Array(samples(seconds)), right: new Float64Array(samples(seconds)) };
  for (const { signal, at: start = 0, gain = 1, pan = 0 } of layers) {
    const offset = samples(start);
    for (let i = 0; i < signal.length && i + offset < out.left.length; i++) {
      const angle = ((at(pan, i / RATE) + 1) * Math.PI) / 4;
      out.left[i + offset]! += signal[i]! * gain * Math.cos(angle) * Math.SQRT2;
      out.right[i + offset]! += signal[i]! * gain * Math.sin(angle) * Math.SQRT2;
    }
  }
  return out;
}

/** A small, soft room: four echoing lines per side that feed each other, darker with every pass. */
export function room(dry: Stereo, wet: number, decay: number): Stereo {
  const lines = (lengths: number[], input: Signal): Signal => {
    const buffers = lengths.map((ms) => new Float64Array(samples(ms / 1000)));
    const gains = lengths.map((ms) => 10 ** ((-3 * ms) / 1000 / decay));
    const dark = lengths.map(() => 0);
    return input.map((x, i) => {
      const taps = buffers.map((b, n) => (dark[n] = dark[n]! + 0.45 * (b[i % b.length]! - dark[n]!)));
      const shared = taps.reduce((a, b) => a + b, 0) / 2;
      buffers.forEach((b, n) => { b[i % b.length] = x + (taps[n]! - shared) * gains[n]!; });
      return taps[0]! - taps[1]! + taps[2]! - taps[3]!;
    });
  };
  const mono = dry.left.map((x, i) => (x + dry.right[i]!) / 2);
  const [left, right] = [lines([11.3, 17.9, 23.7, 31.1], mono), lines([12.7, 16.3, 25.9, 29.3], mono)];
  return { left: dry.left.map((x, i) => x + left[i]! * wet), right: dry.right.map((x, i) => x + right[i]! * wet) };
}

/** Removes DC and rumble, fades the last moments and sets the peak level. */
export function finish(sound: Stereo, peakDb: number, fade = 0.02): Stereo {
  const [left, right] = [sound.left, sound.right].map((s) =>
    shape(filter(s, "high", 25), (t) => Math.min(1, (s.length / RATE - t) / fade))) as [Signal, Signal];
  let peak = 0;
  for (const s of [left, right]) for (const x of s) peak = Math.max(peak, Math.abs(x));
  const gain = 10 ** (peakDb / 20) / peak;
  return { left: shape(left, gain), right: shape(right, gain) };
}
