import { VIDEO_SOURCE_LABELS, VideoSourceIcon, type VideoSourceKind } from "@/components/video-source-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { cn } from "@/lib/utils";

const LOOK: Record<Exclude<VideoSourceKind, "youtube">, string> = {
  twitch: "bg-[#9146ff] text-white",
  kick: "bg-[#53fc18] text-black",
  upload: "bg-foreground text-background",
};

const TILE = "flex size-14 shrink-0 items-center justify-center rounded-2xl shadow-[0_10px_24px_-10px_rgb(28_25_23/0.45)]";

/**
 * Where a video can come from, in the source's own colour. YouTube's icon is the official file on plain
 * white; keep its tile upright and uncovered (docs/youtube-branding.md).
 */
export function SourceTile({ source, className }: { source: VideoSourceKind; className?: string }) {
  if (source === "youtube") return <YouTubeSmallIcon size={22} className={cn(TILE, "bg-white", className)} />;
  return (
    <span title={VIDEO_SOURCE_LABELS[source]} className={cn(TILE, LOOK[source], className)}>
      <VideoSourceIcon source={source} className="size-6" />
    </span>
  );
}
