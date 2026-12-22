import { cn } from "@/lib/utils";

export const SECTION = "px-5 py-16 sm:px-8 md:py-24";

/** Every button that starts a clip. */
export const CTA = "bg-primary text-primary-foreground transition-colors hover:bg-primary/85";

/** The page is black, white and grey: shared parts that use the orange accent follow. */
export const MONO = "[--brand:var(--primary)] [--brand-foreground:var(--primary-foreground)] [--brand-soft:var(--muted)]";

/** For the editor and the calendar, where the accent has to stand apart from black. */
export const MONO_ACCENT = "[--brand:var(--ring)]";

export const DOTS = "pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_1px_1px,currentColor_1px,transparent_0)] bg-size-[26px_26px]";

export function Heading({ title, body, className }: { title: string; body?: string; className?: string }) {
  return (
    <div className={cn("mx-auto max-w-2xl text-center", className)}>
      <h2 className="font-display text-3xl font-bold leading-[1.08] tracking-tight lining-nums text-balance sm:text-4xl [&:lang(zh)]:tracking-normal sm:[&:lang(zh)]:break-keep">{title}</h2>
      {body && <p className="mt-3 text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{body}</p>}
    </div>
  );
}
