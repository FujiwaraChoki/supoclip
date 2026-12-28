import { cn } from "@/lib/utils";

/** The frame every signed-in page sits in, so titles stay put when moving between pages. */
export const PAGE = "mx-auto w-full max-w-[70rem] px-4 pb-16 pt-8 sm:px-8 md:pt-10";

/** The same frame for pages that are read top to bottom, like settings: one centred column. */
export const PAGE_NARROW = "mx-auto w-full max-w-[52rem] px-4 pb-16 pt-8 sm:px-8 md:pt-10";

/** Whatever is current or picked: the same flat grey as the normal button, with no outline or shadow. */
export const SELECTED = "bg-foreground/[0.06] text-foreground";

/** A small text tab, for filters and view switches. */
export const tabClass = (active: boolean) => cn(
  "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium transition-colors sm:h-7",
  active ? SELECTED : "text-muted-foreground hover:bg-foreground/[0.03] hover:text-foreground",
);

export const PAGE_TITLE = "break-words font-display text-[32px] font-[620] leading-tight tracking-[-0.04em] sm:text-4xl";

export const SECTION_TITLE = "font-display text-lg font-semibold tracking-tight";

export function PageHeader({ title, description, actions, tour, className }: {
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Sits opposite the title. */
  actions?: React.ReactNode;
  /** `data-tour` target for the welcome tour. */
  tour?: string;
  className?: string;
}) {
  return (
    <header data-tour={tour} className={cn("flex flex-wrap items-end justify-between gap-x-8 gap-y-4", className)}>
      <div className="min-w-0 max-w-2xl">
        <h1 className={PAGE_TITLE}>{title}</h1>
        {description && <p className="mt-1.5 text-pretty text-sm leading-relaxed text-muted-foreground">{description}</p>}
      </div>
      {actions}
    </header>
  );
}

/** A labelled block: what it is on top, its controls below. */
export function PageSection({ id, tour, titleId, title, description, action, children }: {
  id?: string;
  /** `data-tour` target for the welcome tour. */
  tour?: string;
  /** Names the section after its heading for screen readers. */
  titleId?: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Sits opposite the title. */
  action?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <section id={id} data-tour={tour} aria-labelledby={titleId} className="scroll-mt-6">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h2 id={titleId} className={SECTION_TITLE}>{title}</h2>
          {description && <p className="mt-0.5 text-pretty text-sm leading-relaxed text-muted-foreground">{description}</p>}
        </div>
        {action}
      </div>
      {children && <div className="mt-5 min-w-0">{children}</div>}
    </section>
  );
}
