import Image from "next/image";

/** Generated from CAPTION_TEMPLATES by backend/scripts/render_caption_previews.py. */
export const CLASSIC_TEMPLATES = ["default", "hormozi", "mrbeast", "minimal", "tiktok", "neon", "podcast"] as const;

export function ClassicCaptionPreview({ id, accent }: { id: string; accent?: string }) {
  if (!CLASSIC_TEMPLATES.some((name) => name === id)) {
    // A newer backend may offer styles this frontend has no animation for yet.
    return (
      <span aria-hidden className="flex aspect-[4/3] w-full items-center justify-center bg-zinc-900 text-xs font-bold text-white">
        The&nbsp;<span style={{ color: accent }}>quick</span>&nbsp;brown
      </span>
    );
  }

  const src = `/caption-previews/${id}`;
  return (
    <picture className="block aspect-[4/3] w-full overflow-hidden bg-zinc-900">
      <source media="(prefers-reduced-motion: no-preference)" srcSet={`${src}.gif`} />
      <Image unoptimized src={`${src}.webp`} width={288} height={216} alt="" draggable={false} className="block w-full" />
    </picture>
  );
}
