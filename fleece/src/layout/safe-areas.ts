import type { Box, RegionName } from "../types.ts";

/**
 * What each app draws over a full-screen 1080 x 1920 video: bars at the top and bottom, buttons down the right side.
 * The apps publish wider margins for ads only and move things around with every release, so these are cautious
 * working values for ordinary posts. Everything important is kept clear of all three at once.
 */
export const SAFE_AREAS = {
  shorts: { top: 180, bottom: 380, buttons: { width: 130, from: 900 } },
  tiktok: { top: 150, bottom: 400, buttons: { width: 130, from: 840 } },
  reels: { top: 200, bottom: 400, buttons: { width: 120, from: 960 } },
} as const;

const APPS = Object.values(SAFE_AREAS);
const TOP = Math.max(...APPS.map((a) => a.top));
const BOTTOM = Math.max(...APPS.map((a) => a.bottom));
const BUTTONS = { width: Math.max(...APPS.map((a) => a.buttons.width)), from: Math.min(...APPS.map((a) => a.buttons.from)) };
const MARGIN = 48;
/** Between two heights captions can move to. */
const STEP = 45;

export const DESIGN_WIDTH = 1080;

export type CaptionSlot = "top" | "center" | "bottom";

export interface FrameLayout {
  frame: Box;
  /** Boxes for scenes, clear of the apps' own buttons and text. "full" is the whole frame. */
  regions: Record<RegionName, Box>;
  /** Every box a scene may take when its place is not fixed: the three regions, and heights between them. */
  scenePlaces: { region: RegionName; box: Box }[];
  /** Boxes for the headline: only as tall as three lines, so that it fits between a face and the captions. The closest to them first. */
  titlePlaces: Box[];
  /** Boxes for captions. "center" lies between the regions "top" and "bottom", so it is free beside both. */
  captions: Record<CaptionSlot, Box>;
  /** Every box a caption may move to when its own place is taken, from the top down. */
  captionPlaces: Box[];
  /** Boxes for b-roll, which runs to the edges. */
  media: Record<RegionName, Box>;
}

/** Two lines of captions, without the empty space that lines have above and below. */
const CAPTION = 200;

/** Three lines of a headline. */
const TITLE = 340;

/**
 * All boxes for a video of this height in the 1080-wide design space. `pinned` is the one height captions may have, as
 * a share of the frame. `caption` is how tall a group of them is. `home` is where they usually stand, as a share of the
 * frame, when that is not low in the picture; they may still move from there. `headline` is how tall the opening is.
 */
export function frameLayout(height: number, pinned?: number, caption = CAPTION, home?: number, headline = TITLE): FrameLayout {
  // Only a tall video fills the phone; anything wider is shown between the bars.
  const tall = height >= 1700;
  const top = tall ? TOP : MARGIN;
  const bottom = tall ? height - BOTTOM : height - MARGIN;
  const band = Math.min(caption + 40, Math.round((bottom - top) * 0.22));
  const line = Math.min(caption, band);
  const region = Math.floor((bottom - top - band) / 2);

  /** Centred, and narrow enough to miss the buttons when it reaches down to them. */
  const row = (y: number, h: number): Box => {
    const side = tall && y + h > BUTTONS.from + MARGIN ? BUTTONS.width : MARGIN;
    return { x: side, y, w: DESIGN_WIDTH - 2 * side, h };
  };
  const frame = { x: 0, y: 0, w: DESIGN_WIDTH, h: height };
  const middle = top + region;
  const half = Math.round(height / 2);
  const only = pinned === undefined ? undefined : row(Math.min(height - line, Math.max(0, Math.round(pinned * height - line / 2))), line);
  const captions = only ? { top: only, center: only, bottom: only } : {
    top: row(top, line),
    center: row(middle + Math.round((band - line) / 2), line),
    bottom: row(home !== undefined ? Math.min(bottom - line, Math.max(top, Math.round(home * height - line / 2))) : tall ? Math.round(height * 0.7 - line / 2) : bottom - line, line),
  };
  const heights = new Set([...Object.values(captions).map((box) => box.y), top + region, bottom - region - line, bottom - line]);
  for (let y = top; y <= bottom - line; y += STEP) heights.add(y);
  const regions = {
    top: row(top, region),
    center: row(Math.round((top + bottom - region) / 2), region),
    bottom: row(bottom - region, region),
    full: frame,
  };
  const title = Math.min(headline, region), titles: Box[] = [];
  for (let y = top; y <= bottom - title; y += STEP) titles.push(row(y, title));
  if (titles.at(-1)!.y < bottom - title) titles.push(row(bottom - title, title));
  const apart = (box: Box): number => Math.abs(box.y + box.h / 2 - captions.bottom.y - captions.bottom.h / 2);
  const between: Box[] = [];
  for (let y = top + STEP; y < bottom - region; y += STEP) if (Math.abs(y - regions.center.y) > STEP / 2) between.push(row(y, region));
  return {
    frame,
    regions,
    scenePlaces: [...Object.entries(regions).map(([name, box]) => ({ region: name as RegionName, box })), ...between.map((box) => ({ region: "center" as const, box }))],
    titlePlaces: titles.sort((a, b) => apart(a) - apart(b)),
    captions,
    captionPlaces: only ? [only] : [...heights].sort((a, b) => a - b).map((y) => row(y, line)),
    media: {
      top: { ...frame, h: half },
      center: { ...frame, y: Math.round(height / 4), h: half },
      bottom: { ...frame, y: half, h: height - half },
      full: frame,
    },
  };
}

export const overlap = (a: Box, b: Box): number =>
  Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
