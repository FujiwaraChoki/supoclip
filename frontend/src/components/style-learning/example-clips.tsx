import { SamplePicture } from "@/components/style-learning/sample-picture";
import { cn } from "@/lib/utils";

/** Three kinds of finished clip, as small drawn cards: where somebody is asked for theirs. */
const CLIPS = [
  { whole: false, title: "bg-white rounded-[2px]", caption: "bg-[#22E36A] w-1/2" },
  { whole: true, title: "bg-white/80 h-[2.5%]! rounded-full", caption: "bg-white/80 w-1/3 h-[2.5%]!" },
  { whole: false, title: "bg-[#FFE14D] rounded-[2px]", caption: "bg-white w-2/3" },
] as const;

export function ExampleClip({ index, className }: { index: 0 | 1 | 2; className?: string }) {
  const clip = CLIPS[index];
  return (
    <span aria-hidden className={cn("relative block aspect-[9/16] overflow-hidden", className)}>
      <SamplePicture whole={clip.whole} still />
      <span className={cn("absolute inset-x-[16%] top-[10%] h-[8%]", clip.title)} />
      <span className={cn("absolute bottom-[16%] left-1/2 h-[5%] -translate-x-1/2 rounded-[1px]", clip.caption)} />
    </span>
  );
}
