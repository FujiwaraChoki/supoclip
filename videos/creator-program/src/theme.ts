import { loadFont as loadGeist } from "@remotion/google-fonts/Geist";
import { loadFont as loadGeistMono } from "@remotion/google-fonts/GeistMono";
import { loadFont as loadSyne } from "@remotion/google-fonts/Syne";

// Tokens from frontend/src/app/globals.css (light theme).
export const color = {
  canvas: "oklch(0.985 0.002 75)",
  background: "oklch(1 0 0)",
  foreground: "oklch(0.147 0.004 49.25)",
  primary: "oklch(0.216 0.006 56.043)",
  primaryForeground: "oklch(0.985 0.001 106.423)",
  muted: "oklch(0.97 0.001 106.424)",
  mutedForeground: "oklch(0.553 0.013 58.071)",
  border: "oklch(0.923 0.003 48.717)",
  brand: "oklch(0.64 0.2 38)",
  brandSoft: "oklch(0.96 0.03 50)",
  success: "oklch(0.52 0.14 150)",
};

export const font = {
  display: loadSyne("normal", { weights: ["700", "800"] }).fontFamily,
  sans: loadGeist("normal", { weights: ["400", "500", "600"] }).fontFamily,
  mono: loadGeistMono("normal", { weights: ["500"] }).fontFamily,
};

export const FPS = 30;
