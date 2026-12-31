import { cn } from "@/lib/utils";

export const SECTION = "px-5 py-16 sm:px-8 md:py-24";

/** Every button that starts a clip. */
export const CTA = "bg-primary text-primary-foreground transition-colors hover:bg-primary/85";

/** The page is black, white and grey: shared parts that use the orange accent follow. */
export const MONO = "[--brand:var(--primary)] [--brand-foreground:var(--primary-foreground)] [--brand-soft:var(--muted)]";

/** For the editor and the calendar, where the accent has to stand apart from black. */
export const MONO_ACCENT = "[--brand:var(--ring)]";

export const DISPLAY = "font-display font-bold tracking-tight text-balance [&:lang(zh)]:tracking-normal sm:[&:lang(zh)]:break-keep";

export function Heading({ title, body, center, className }: { title: string; body?: string; center?: boolean; className?: string }) {
  return (
    <div className={cn("max-w-3xl", center && "mx-auto text-center", className)}>
      <h2 className={cn(DISPLAY, "text-[2rem] leading-[1.06] lining-nums sm:text-5xl")}>{title}</h2>
      {body && <p className={cn("mt-4 max-w-[52ch] text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg", center && "mx-auto")}>{body}</p>}
    </div>
  );
}
