import type { SoundName } from "../types.ts";
import { drive, filter, finish, glide, mixdown, noise, room, saw, shape, sine, strike, sweep, swell } from "./dsp.ts";
import type { Curve, Layer, Signal, Stereo } from "./dsp.ts";

/** The first milliseconds of a hit: what makes it cut through a mix. */
const click = (seed: number, hertz: number, decay: number): Signal =>
  shape(filter(noise(decay * 1.5, seed), "band", hertz, 1.1), strike(0.0004, decay));

/** A struck bell or metal bar: partials that are not in tune with each other, the high ones dying first. */
const BELL = [[1, 1, 1], [2.003, 0.45, 0.72], [2.76, 0.32, 0.5], [4.07, 0.16, 0.32], [5.43, 0.1, 0.2], [8.2, 0.05, 0.1]] as const;
const bell = (hertz: number, decay: number, attack = 0.0015): Layer[] =>
  BELL.filter(([ratio]) => ratio * hertz < 16_000).map(([ratio, gain, life], i) => ({
    signal: shape(sine(decay * life, hertz * ratio, i * 0.13), strike(attack, decay * life)),
    gain,
    pan: i % 2 ? 0.25 : -0.25,
  }));

const later = (layers: Layer[], at: number, gain = 1, pan?: Curve): Layer[] =>
  layers.map((layer) => ({ ...layer, at: (layer.at ?? 0) + at, gain: (layer.gain ?? 1) * gain, pan: pan ?? layer.pan }));

/** Air rushing past: two independent noises, so it is wide, through a moving band. */
function air(seconds: number, seed: number, band: Curve, q: number, level: Curve, pan: (t: number) => number): Layer[] {
  const side = (n: number) => shape(filter(filter(noise(seconds, seed + n), "band", band, q), "band", band, 0.6), level);
  return [
    { signal: side(0), pan: (t) => clampPan(pan(t) - 0.35) },
    { signal: side(1), pan: (t) => clampPan(pan(t) + 0.35) },
  ];
}
const clampPan = (value: number): number => Math.max(-1, Math.min(1, value));
/** Low, then high, then low again: how something sounds as it flies past. */
const flyby = (low: number, high: number, end: number, peak: number, seconds: number) => (t: number): number =>
  t < peak ? low * (high / low) ** Math.sin(((Math.PI / 2) * t) / peak) : end * (high / end) ** (Math.cos((Math.PI * (t - peak)) / (seconds - peak)) / 2 + 0.5);

const RECIPES: Record<SoundName, () => Stereo> = {
  /** A lip-pop: a very short note that slides up. */
  pop: () => finish(room(mixdown(0.2, [
    { signal: shape(sine(0.12, (t) => 380 + 620 * (1 - Math.exp(-t / 0.018))), strike(0.0015, 0.1)) },
    { signal: shape(sine(0.06, (t) => 760 + 900 * (1 - Math.exp(-t / 0.014))), strike(0.001, 0.045)), gain: 0.22 },
    { signal: click(11, 3200, 0.008), gain: 0.35 },
  ]), 0.05, 0.15), -8),

  tick: () => finish(room(mixdown(0.09, [
    { signal: shape(sine(0.04, 2350), strike(0.0003, 0.022)), gain: 0.6 },
    { signal: shape(sine(0.03, 5120), strike(0.0003, 0.014)), gain: 0.4 },
    { signal: click(21, 6500, 0.006), gain: 0.9 },
  ]), 0.05, 0.08), -13),

  whoosh: () => finish(room(mixdown(0.62, [
    ...air(0.55, 31, flyby(260, 2100, 420, 0.26, 0.55), 0.9, swell(0.26, 0.55, 2.4), (t) => -0.5 + t * 1.8),
    ...later(air(0.55, 35, flyby(120, 480, 150, 0.27, 0.55), 0.8, swell(0.27, 0.52, 2), () => 0), 0, 0.8),
  ]), 0.12, 0.3), -10),

  swoosh: () => finish(room(mixdown(0.36, [
    ...air(0.3, 41, flyby(800, 5200, 1500, 0.11, 0.3), 1.1, swell(0.11, 0.3, 2.2), (t) => 0.5 - t * 3.2),
    ...later(air(0.3, 45, flyby(300, 1300, 500, 0.12, 0.3), 0.8, swell(0.12, 0.28, 2), () => 0), 0, 0.5),
  ]), 0.1, 0.2), -11),

  /** Cinematic hit: a sub that drops, a body for phone speakers, a crack, and a short dark tail. */
  impact: () => finish(room(mixdown(1.1, [
    { signal: drive(shape(sine(0.95, glide(125, 44, 0.16)), strike(0.002, 0.85)), 1.8) },
    { signal: drive(shape(sine(0.35, glide(420, 160, 0.09)), strike(0.001, 0.3)), 3), gain: 0.75 },
    { signal: shape(filter(noise(0.3, 51), "low", glide(5200, 350, 0.12)), strike(0.0008, 0.22)), gain: 1.3 },
    { signal: click(53, 2600, 0.014), gain: 1.2 },
  ]), 0.16, 0.7), -3, 0.15),

  /** Builds for 1.5 s and stops dead, ready for a hit. */
  riser: () => {
    const rise = (t: number): number => (Math.min(1, t / 1.42) ** 2.2) * (t > 1.42 ? Math.max(0, 1 - (t - 1.42) / 0.06) : 1);
    const pulse = (t: number): number => 0.78 + 0.22 * Math.sin(2 * Math.PI * (5 * t + 3.2 * t * t));
    const tone = (cents: number) => {
      const base = 146.8 * 2 ** (cents / 1200);
      return filter(saw(1.5, (t) => base * Math.exp(Math.LN2 * 2 * (t / 1.5) ** 1.3), 24), "low", sweep(500, 5200, 1.45));
    };
    return finish(room(mixdown(1.55, [
      ...air(1.5, 61, sweep(350, 7800, 1.45), 1.4, (t) => rise(t) * pulse(t), () => 0),
      { signal: shape(tone(-9), rise), gain: 0.1, pan: -0.5 },
      { signal: shape(tone(8), rise), gain: 0.1, pan: 0.5 },
    ]), 0.1, 0.2), -11, 0.01);
  },

  ding: () => finish(room(mixdown(1.6, [
    ...bell(1318.5, 1.5),
    { signal: click(71, 5200, 0.005), gain: 0.25 },
  ]), 0.08, 0.6), -12, 0.2),

  /** One key: the cap going down, the board under it, and the quieter way back up. */
  type: () => finish(room(mixdown(0.13, [
    { signal: click(81, 3400, 0.011) },
    { signal: shape(sine(0.03, glide(420, 300, 0.02)), strike(0.0006, 0.026)), gain: 0.5 },
    { signal: click(83, 4600, 0.007), at: 0.058, gain: 0.32 },
  ]), 0.05, 0.08), -13),

  /** Drawer, then two bells: "cha-ching". */
  cash: () => finish(room(mixdown(1.35, [
    ...[0, 0.028, 0.052, 0.074].map((at, i) => ({ signal: click(91 + i, 3000 + i * 500, 0.016), at, gain: 0.5 + i * 0.1 })),
    { signal: shape(filter(noise(0.1, 97), "band", 5200, 1.2), swell(0.07, 0.1)), gain: 0.35 },
    ...later(bell(2093, 0.9), 0.11, 0.8),
    ...later(bell(2637, 1.15), 0.165, 1),
    ...[0.21, 0.26, 0.33].flatMap((at, i) => later(bell(3951 + i * 610, 0.22), at, 0.13, i - 1)),
  ]), 0.08, 0.45), -11, 0.15),

  /** Wrong answer: two short, low, muffled notes. */
  buzz: () => {
    const gate = (t: number): number => Math.min(1, t / 0.006, Math.max(0, (0.15 - t) / 0.02));
    const note = (hertz: number) => shape(filter(filter(saw(0.15, hertz, 30), "low", 1500), "low", 2200), gate);
    const pair: Layer[] = [{ signal: note(147), pan: -0.3 }, { signal: note(155.6), pan: 0.3 }];
    return finish(room(mixdown(0.42, [...pair, ...later(pair, 0.19, 0.95)]), 0.05, 0.12), -14);
  },

  /** Small bells running upwards, scattered left and right. */
  sparkle: () => finish(room(mixdown(1.25, [
    ...[2349, 2794, 3520, 3136, 4699, 4186, 5588, 7040].flatMap((hertz, i) =>
      later(bell(hertz, 0.5 - i * 0.03, 0.002), i * 0.055 + (i % 3) * 0.008, 0.9 - i * 0.07, i % 2 ? 0.7 : -0.7)),
    ...later(air(0.7, 101, 9000, 0.8, swell(0.2, 0.7), () => 0), 0, 0.12),
  ]), 0.16, 0.7), -15, 0.2),

  thud: () => finish(room(mixdown(0.34, [
    { signal: drive(shape(sine(0.24, glide(170, 68, 0.06)), strike(0.002, 0.2)), 1.6) },
    { signal: shape(filter(noise(0.12, 111), "low", 520), strike(0.001, 0.07)), gain: 0.9 },
    { signal: click(113, 1400, 0.01), gain: 0.25 },
  ]), 0.06, 0.18), -6),
};

export const SOUND_NAMES = Object.keys(RECIPES) as SoundName[];
export const isSoundName = (name: string): name is SoundName => Object.hasOwn(RECIPES, name);
export const synthesize = (name: SoundName): Stereo => RECIPES[name]();
