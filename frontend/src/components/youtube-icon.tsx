import { cn } from "@/lib/utils";

// The official YouTube icon, unmodified, from YouTube's brand resources
// (https://brand.youtube/youtube-icon). The files in public/brand/youtube/ are the
// "Digital" PNGs exactly as downloaded: never recolour, rotate, stretch, crop or put
// effects on them, and never place them on a tile that changes how they read.
//
// Each file's artboard already carries the clear space the guidelines ask for (about
// one triangle on every side), so the image is drawn whole and nothing else may sit
// inside its box. That is why `size` is the height of the red artwork, not of the image.
//
// YouTube's brand page sets a minimum height of 100px for digital use. Compact UI (rows,
// badges, chips) has no room for that, so below it we never draw the icon: we write the
// name "YouTube" instead, or nothing when the name is already printed next to it.
// The one exception is YouTubeSmallIcon: separate official files made for small sizes.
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

/** Smallest artwork height YouTube's brand page allows for digital use (100px); see docs/youtube-branding.md. */
export const YOUTUBE_ICON_MIN_SIZE = 100;

/**
 * YouTube, for a row, badge or card: the official icon when there is room for it, else the name.
 *
 * - `size`: height of the red artwork in px. Below `YOUTUBE_ICON_MIN_SIZE` (the default) the
 *   icon is not drawn; the name "YouTube" is written in the surrounding text style instead.
 * - `labelled`: the name "YouTube" is already printed next to this spot, so a compact size draws nothing.
 * - `variant`: `red` is the default; `white` or `almostblack` (triangle knocked out) only where the
 *   red icon is hard to see against the background.
 * - `href`: where it points, ideally the video or channel the row is about. `null` draws a plain image,
 *   for use inside a parent that is already a link or button.
 * - `className`: layout only (margin, opacity, flex). Width and height are always set from `size`.
 */
export function YouTubeIcon({
  size,
  variant = "red",
  href = YOUTUBE_URL,
  label = "YouTube",
  labelled = false,
  className,
}: {
  size?: number;
  variant?: YouTubeIconVariant;
  href?: string | null;
  label?: string;
  labelled?: boolean;
  className?: string;
}) {
  if (size === undefined || size < YOUTUBE_ICON_MIN_SIZE) {
    if (labelled) return null;
    const nameClass = cn("shrink-0 whitespace-nowrap font-medium", className);
    if (href === null) {
      return <span data-youtube-name="" className={nameClass}>YouTube</span>;
    }
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={label}
        data-youtube-name=""
        className={cn(nameClass, "underline-offset-4 hover:underline")}
      >
        YouTube
      </a>
    );
  }
  // Unrounded, so the image keeps the artwork's exact proportions at every size.
  const height = (size * IMAGE_HEIGHT) / ARTWORK_HEIGHT;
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

// YouTube's own small-use icons, for the 12-22px range its API branding guidelines allow
// (https://developers.google.com/youtube/terms/branding-guidelines). Each file is drawn for one
// height, so only these sizes exist: never scale one to another size.
const SMALL = {
  14: { src: "/brand/youtube/yt_icon_red_small_14px.svg", width: 19.99 },
  22: { src: "/brand/youtube/yt_icon_red_small_22px.svg", width: 31.41 },
} as const;

/**
 * The red YouTube icon at a small size, linking to YouTube unless `href` is null (inside a field, or next to a
 * heading that names the platform). Keep it upright with nothing over it.
 */
export function YouTubeSmallIcon({
  size,
  href = YOUTUBE_URL,
  className,
}: {
  size: keyof typeof SMALL;
  href?: string | null;
  className?: string;
}) {
  const { src, width } = SMALL[size];
  const layout = cn("inline-flex shrink-0 items-center justify-center", className);
  // eslint-disable-next-line @next/next/no-img-element -- the official file must be served byte for byte
  const image = <img src={src} alt="YouTube" draggable={false} data-youtube-icon="small" className="block max-w-none select-none" style={{ width, height: size }} />;
  if (href === null) return <span className={layout}>{image}</span>;
  return <a href={href} target="_blank" rel="noopener noreferrer" className={layout}>{image}</a>;
}

// The icon is sized from `size`, so drop the Tailwind box-size classes the monochrome marks
// use; what is left is layout (margin, opacity, flex) and text style for the written name.
export function youtubeLayoutClass(className: string | undefined) {
  return className
    ?.split(/\s+/)
    .filter((token) => token && !/^(sm:|md:|lg:)?(size|h|w)-/.test(token))
    .join(" ");
}
