import { cn } from "@/lib/utils";

// The official YouTube icon, unmodified, from YouTube's brand resources
// (https://brand.youtube/youtube-icon). The files in public/brand/youtube/ are the
// "Digital" PNGs exactly as downloaded: never recolour, rotate, stretch, crop or put
// effects on them, and never place them on a tile that changes how they read.
//
// Each file's artboard already carries the clear space the guidelines ask for (about
// one triangle on every side), so the image is drawn whole and nothing else may sit
// inside its box. That is why `size` is the height of the red artwork, not of the image.
const SOURCES = {
  red: "/brand/youtube/yt_icon_red_digital.png",
  white: "/brand/youtube/yt_icon_white_digital.png",
  almostblack: "/brand/youtube/yt_icon_almostblack_digital.png",
} as const;

export type YouTubeIconVariant = keyof typeof SOURCES;

export const YOUTUBE_URL = "https://www.youtube.com/";

const IMAGE_WIDTH = 1255;
const IMAGE_HEIGHT = 1075;
const ARTWORK_HEIGHT = 578;

/** Smallest artwork height we draw. YouTube's brand page lists 100px for digital use; see docs/youtube-branding.md. */
export const YOUTUBE_ICON_MIN_SIZE = 20;

/**
 * The YouTube icon, as a link back to YouTube (the guidelines require it to be clickable).
 *
 * - `size`: height of the red artwork in px (at least `YOUTUBE_ICON_MIN_SIZE`).
 * - `variant`: `red` is the default; `white` or `almostblack` (triangle knocked out) only where the
 *   red icon is hard to see against the background.
 * - `href`: where it points, ideally the video or channel the row is about. `null` draws a plain image,
 *   for use inside a parent that is already a link or button.
 * - `className`: layout only (margin, opacity, flex). Width and height are always set from `size`.
 */
export function YouTubeIcon({
  size = YOUTUBE_ICON_MIN_SIZE,
  variant = "red",
  href = YOUTUBE_URL,
  label = "YouTube",
  className,
}: {
  size?: number;
  variant?: YouTubeIconVariant;
  href?: string | null;
  label?: string;
  className?: string;
}) {
  // Unrounded, so the image keeps the artwork's exact proportions at every size.
  const height = (Math.max(size, YOUTUBE_ICON_MIN_SIZE) * IMAGE_HEIGHT) / ARTWORK_HEIGHT;
  const width = (height * IMAGE_WIDTH) / IMAGE_HEIGHT;
  const image = (
    // eslint-disable-next-line @next/next/no-img-element -- the official file must be served byte for byte
    <img
      src={SOURCES[variant]}
      alt={label}
      width={IMAGE_WIDTH}
      height={IMAGE_HEIGHT}
      draggable={false}
      data-youtube-icon={variant}
      className="block max-w-none select-none"
      style={{ width, height }}
    />
  );
  if (href === null) {
    return (
      <span className={cn("inline-flex shrink-0", className)} style={{ width, height }}>
        {image}
      </span>
    );
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={label}
      className={cn("inline-flex shrink-0", className)}
      style={{ width, height }}
    >
      {image}
    </a>
  );
}

// The icon is sized from `size`, so drop the Tailwind size and colour classes the
// monochrome marks use; what is left is layout (margin, opacity, flex).
export function youtubeLayoutClass(className: string | undefined) {
  return className
    ?.split(/\s+/)
    .filter((token) => token && !/^(sm:|md:|lg:)?(size|h|w)-/.test(token) && !token.startsWith("text-"))
    .join(" ");
}
