import { VIDEO_SOURCE_LABELS, VideoSourceIcon } from "@/components/video-source-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { cn } from "@/lib/utils";

/** Where a video can come from, with each platform's own logo. Only on plain white (docs/youtube-branding.md). */
export function Sources({ lead, className }: { lead: string; className?: string }) {
  return (
    <p className={cn("flex flex-wrap items-center justify-center gap-x-5 gap-y-2 font-semibold tracking-tight", className)}>
      <span className="font-normal tracking-normal text-muted-foreground max-sm:sr-only">{lead}</span>
      <span className="flex items-center gap-2"><YouTubeSmallIcon size={22} />{VIDEO_SOURCE_LABELS.youtube}</span>
      <span className="flex items-center gap-2"><VideoSourceIcon source="twitch" aria-hidden className="size-5.5 text-[#9146ff]" />{VIDEO_SOURCE_LABELS.twitch}</span>
      <span className="flex items-center gap-2"><span className="flex size-6 items-center justify-center rounded-md bg-black"><VideoSourceIcon source="kick" aria-hidden className="size-3.5 text-[#53fc18]" /></span>{VIDEO_SOURCE_LABELS.kick}</span>
    </p>
  );
}
