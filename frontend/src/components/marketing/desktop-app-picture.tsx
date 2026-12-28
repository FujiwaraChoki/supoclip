import Image from "next/image";

import { cn } from "@/lib/utils";

/** The desktop app with a finished project; the people are drawn (desktop/README.md). */
export function DesktopAppPicture({ alt, priority, className }: { alt: string; priority?: boolean; className?: string }) {
  return (
    <Image
      src="/desktop/app.webp"
      alt={alt}
      width={1740}
      height={1170}
      priority={priority}
      sizes="(min-width: 1152px) 1088px, 100vw"
      className={cn("h-auto w-full rounded-xl border shadow-[0_40px_80px_-40px_oklch(0.2_0.01_50/0.45)] sm:rounded-2xl", className)}
    />
  );
}
