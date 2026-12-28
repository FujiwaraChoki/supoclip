"use client";

import { useEffect, useRef, useState, type ReactElement, type ReactNode } from "react";

import { ChevronDownIcon } from "@/components/icons";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

export type SettingsSection = {
  id: string;
  label: string;
  /** The current choice, so the list reads without opening anything. */
  value?: string;
  /** A control for the whole section, beside its label while it is open. */
  action?: ReactNode;
  content: ReactNode;
};

/** Space kept between the menu and the edge of the window. */
const EDGE = 12;

function tourOnScreen(): boolean {
  return typeof document !== "undefined" && document.querySelector("[data-feature-tour-settings]") !== null;
}

/** The composer's one settings menu: a short list of what is set, each line opening its choices in place. */
export function ComposerSettings({ trigger, sections, label, footer }: { trigger: ReactElement; sections: readonly SettingsSection[]; label: string; footer?: ReactNode }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [maxHeight, setMaxHeight] = useState<number>();
  const openRow = useRef<HTMLDivElement | null>(null);

  // A taller section above may just have closed: keep the one that opened in view, its label first.
  useEffect(() => {
    openRow.current?.scrollIntoView?.({ block: "nearest" });
    openRow.current?.firstElementChild?.scrollIntoView?.({ block: "nearest" });
  }, [openId]);

  const toggle = (id: string, menu: HTMLElement | null) => {
    // Grow only into the room on the side the menu opened on: one that outgrows it would jump to the other side of the chip.
    if (openId === null && menu) {
      const { top, bottom } = menu.getBoundingClientRect();
      const room = Math.floor(menu.dataset.side === "top" ? bottom : window.innerHeight - top) - EDGE - 1;
      setMaxHeight(Math.max(room, Math.ceil(bottom - top)));
    }
    setOpenId(openId === id ? null : id);
  };

  return (
    <Popover onOpenChange={(open) => { if (!open) { setOpenId(null); setMaxHeight(undefined); } }}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent
        align="start"
        collisionPadding={EDGE}
        aria-label={label}
        style={maxHeight ? { maxHeight: `min(34rem, ${maxHeight}px)` } : undefined}
        className="flex max-h-[min(34rem,var(--radix-popover-content-available-height))] w-[min(94vw,25rem)] flex-col overflow-y-auto rounded-2xl p-2"
        // A feature tour step that points into this menu keeps it open: its own card, the focus coming back from its opening
        // dialog and clicks on the dimmed page would otherwise close the menu under the step that points into it.
        onInteractOutside={(event) => { if (tourOnScreen()) event.preventDefault(); }}
      >
        {sections.map((section) => {
          const open = section.id === openId;
          return (
            <div key={section.id} ref={open ? openRow : undefined} className="shrink-0">
              <div className="flex items-center gap-3">
              <button
                type="button"
                id={`composer-settings-row-${section.id}`}
                aria-expanded={open}
                aria-controls={open ? `composer-settings-panel-${section.id}` : undefined}
                onClick={(event) => toggle(section.id, event.currentTarget.closest<HTMLElement>("[data-side]"))}
                className="flex h-10 min-w-0 flex-1 items-center gap-3 rounded-lg px-3 text-left text-sm transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="shrink-0 font-medium">{section.label}</span>
                <span className="min-w-0 flex-1 truncate text-right text-muted-foreground">{!open && section.value}</span>
                <ChevronDownIcon className={cn("size-3 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} aria-hidden />
              </button>
              {open && section.action && <span className="mr-3 flex shrink-0">{section.action}</span>}
              </div>
              {open && (
                <div id={`composer-settings-panel-${section.id}`} role="group" aria-labelledby={`composer-settings-row-${section.id}`} className="px-3 pb-4 pt-1.5">
                  {section.content}
                </div>
              )}
            </div>
          );
        })}
        {footer}
      </PopoverContent>
    </Popover>
  );
}
