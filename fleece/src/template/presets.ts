/**
 * Names and default lengths (milliseconds) of everything a template can ask the runtime to do.
 * The runtime animates with this table and expandTemplate computes `settled` from it, so there is one copy.
 *
 * When a template leaves `dur` out, `data-dur` is left out too and the length comes from here. Entrances and exits are
 * then multiplied by the theme's `motion`; counts and tweens are not. An explicit `dur` is never scaled.
 */

/** Entrances. `type` and `draw` are the time for the whole text or line, not per letter. */
export const IN_MS = {
  pop: 420,
  rise: 440,
  drop: 460,
  left: 440,
  right: 440,
  slam: 320,
  fade: 260,
  zoom: 480,
  blur: 480,
  wipe: 460,
  type: 700,
  draw: 700,
} as const;

/** An entrance named after a `@keyframes` in the template. */
export const KEYFRAMES_IN_MS = 500;

/** Exits. They finish at `until`, so they start this much earlier. */
export const OUT_MS = { fade: 200, fall: 280, rise: 260, zoom: 240, left: 260, right: 260, wipe: 280 } as const;

/** One cycle of a loop. */
export const LOOP_MS = { float: 2600, pulse: 1200, shake: 420, spin: 4000, wiggle: 900 } as const;

export const COUNT_MS = 600;
export const TWEEN_MS = 600;

/** Delay between parts when `split` is set and `stagger` is not. expandTemplate always writes `data-stagger`. */
export const STAGGER_MS = { words: 60, letters: 28 } as const;

/** Every layer fades out over its last moments. */
export const LAYER_FADE_MS = 160;

export const EASES = ["linear", "out", "inout", "back"] as const;

/** Classes every shadow root gets. `on` is set by the runtime between `on` and `off`. */
export const CLASSES = [
  "loud", "body", "accent", "accent2", "good", "bad", "pill", "card", "emoji", "row", "stack", "muted", "num", "on",
] as const;

/** CSS variables every shadow root gets from the theme. */
export const THEME_VARS = [
  "--accent", "--accent2", "--text", "--ink", "--surface", "--good", "--bad", "--radius", "--stroke",
  "--font-display", "--font-body", "--halo", "--case",
  // Text that is readable on a colour, and a shade of the colour that is readable on the surface.
  "--on-surface", "--on-accent", "--on-accent2", "--on-good", "--on-bad",
  "--accent-on-surface", "--accent2-on-surface", "--good-on-surface", "--bad-on-surface",
] as const;

/** Built-in sounds, the same names as SoundName. */
export const SOUNDS = [
  "pop", "tick", "whoosh", "swoosh", "impact", "riser", "ding", "type", "cash", "buzz", "sparkle", "thud",
] as const;
