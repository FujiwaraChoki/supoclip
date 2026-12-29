import type { ReactNode } from "react";

import { PAGE } from "@/components/app/page";
import { cn } from "@/lib/utils";

/** The line at the bottom of a step: what is still missing or worth knowing, and the way on. Above the tab bar on phones, and below the feedback button. */
export function PageFoot({ hint, children }: { hint: string; children: ReactNode }) {
  return (
    <div data-page-foot="" className="sticky bottom-[calc(4rem+env(safe-area-inset-bottom))] z-20 mt-auto border-t bg-background/95 backdrop-blur md:bottom-0">
      <div className={cn(PAGE, "flex items-center justify-between gap-4 py-3 md:py-3")}>
        <p role="status" className="min-w-0 text-pretty text-sm text-muted-foreground">{hint}</p>
        <div className="flex shrink-0 items-center gap-2">{children}</div>
      </div>
    </div>
  );
}
