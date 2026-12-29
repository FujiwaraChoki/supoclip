/** Clips as brightness, for the dots. One strip of `COLUMNS` x `ROWS` cells, each 9:16. */

export const COLUMNS = 72;
export const ROWS = 128;
const SIZE = COLUMNS * ROWS;

const clamp = (value: number) => Math.max(0, Math.min(1, value));

/** The darkest and lightest part of a picture that count, 0 to 255. */
export type Levels = { low: number; high: number };

/**
 * How much ink each dot of a picture gets, as the red of RGBA pixels. Stretched between its darkest and lightest
 * parts, so dark footage still reads. On a dark page the dots are light, so there they stand for the light parts.
 * `FILM_FRAGMENT` does the same to a playing clip.
 */
export function inkOf(pixels: Uint8ClampedArray, light: boolean): { ink: Uint8Array; levels: Levels } {
  const ink = new Uint8Array(SIZE * 4);
  const luma = new Float32Array(SIZE);
  const histogram = new Uint32Array(256);
  for (let i = 0; i < SIZE; i++) {
    luma[i] = pixels[i * 4] * 0.3 + pixels[i * 4 + 1] * 0.59 + pixels[i * 4 + 2] * 0.11;
    histogram[luma[i] | 0]++;
  }
  let low = 0;
  let high = 255;
  for (let sum = histogram[0]; sum < SIZE * 0.04 && low < 255; sum += histogram[low]) low++;
  for (let sum = histogram[255]; sum < SIZE * 0.03 && high > 0; sum += histogram[high]) high--;
  for (let i = 0; i < SIZE; i++) {
    const level = Math.pow(clamp((luma[i] - low) / (high - low || 1)), 0.68);
    ink[i * 4] = 255 * Math.sqrt(light ? level : 1 - level);
  }
  return { ink, levels: { low, high } };
}

/** Draws any picture or video frame into a cell, cut to 9:16 like the preview over it. */
export function cover(context: CanvasRenderingContext2D, source: CanvasImageSource, width: number, height: number) {
  const scale = Math.max(COLUMNS / width, ROWS / height);
  context.drawImage(source, (COLUMNS - width * scale) / 2, (ROWS - height * scale) / 2, width * scale, height * scale);
}

/** For a clip without a poster: a plain frame with a play sign. */
export function drawBlank(context: CanvasRenderingContext2D) {
  const shade = context.createLinearGradient(0, 0, 0, ROWS);
  shade.addColorStop(0, "#8b8b8b");
  shade.addColorStop(1, "#3c3c3c");
  context.fillStyle = shade;
  context.fillRect(0, 0, COLUMNS, ROWS);
  context.fillStyle = "#fff";
  context.beginPath();
  context.moveTo(27, 50);
  context.lineTo(51, 64);
  context.lineTo(27, 78);
  context.fill();
}
