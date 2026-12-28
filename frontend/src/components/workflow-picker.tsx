"use client";

import { useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { isWorkflow, WORKFLOWS, type Workflow, type WorkflowsInfo } from "@/lib/workflows";
import {
  HighlightsIcon, type Icon, type IconProps, RecapIcon, SeriesPartsIcon, TopicIcon, TrailerIcon,
} from "@/components/icons";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const UNAVAILABLE: WorkflowsInfo = { enabled: false, workflows: [], topic_max_chars: 0, instructions_max_chars: 0 };

export const workflowsInfoKey = ["workflows-info"] as const;

/**
 * A network error or a 5xx throws, so a refresh that fails keeps the flags already known;
 * any other answer that isn't a workflow list (a 404 from an older backend) means unavailable.
 */
async function loadWorkflowsInfo(): Promise<WorkflowsInfo> {
  const response = await fetch("/api/tasks/workflows", { cache: "no-cache" });
  if (response.status >= 500) throw new Error(`Failed to fetch workflows: ${response.status}`);
  const data = (response.ok ? await response.json().catch(() => null) : null) as Partial<WorkflowsInfo> | null;
  return data && Array.isArray(data.workflows) ? { ...UNAVAILABLE, ...data, enabled: data.enabled === true } as WorkflowsInfo : UNAVAILABLE;
}

/**
 * `GET /tasks/workflows` for the signed-in user: null while loading, and
 * disabled when the request fails, so the create screen falls back to plain
 * highlights.
 */
export function useWorkflowsInfo(active = true): WorkflowsInfo | null {
  const { data, isError } = useQuery({
    queryKey: workflowsInfoKey,
    queryFn: loadWorkflowsInfo,
    enabled: active,
    // The shell's command palette and the create screen both ask; one request serves both.
    staleTime: 5_000,
    retry: false,
  });
  if (!active) return null;
  return data ?? (isError ? UNAVAILABLE : null);
}

/** Workflows the user may pick right now. Empty unless the server explicitly enables them. */
export function availableWorkflows(info: WorkflowsInfo | null): ReadonlySet<Workflow> {
  if (info?.enabled !== true) return new Set();
  return new Set(info.workflows.filter((entry) => entry.available === true && isWorkflow(entry.id)).map((entry) => entry.id));
}

/**
 * "What do you want to make?" as one row inside the composer: a radio group with arrow-key navigation.
 * Only the picked workflow spells out its name; the others name themselves in a popup.
 */
export function WorkflowPicker({ value, onChange, disabled, available, labelId }: {
  value: Workflow;
  onChange: (workflow: Workflow) => void;
  disabled?: boolean;
  available: ReadonlySet<Workflow>;
  labelId?: string;
}) {
  const t = useTranslations("home");
  const refs = useRef(new Map<Workflow, HTMLButtonElement>());
  const options = WORKFLOWS.filter((id) => available.has(id));
  const focusable = options.includes(value) ? value : options[0];

  const move = (from: Workflow, step: number) => {
    const index = options.indexOf(from);
    const next = options[(index + step + options.length) % options.length];
    if (!next) return;
    onChange(next);
    refs.current.get(next)?.focus();
  };

  return (
    <div data-tour="workflow-picker" role="radiogroup" aria-labelledby={labelId} aria-disabled={disabled || undefined} className="flex gap-0.5 overflow-x-auto px-2 pt-2 [scrollbar-width:none] sm:px-3 sm:pt-3">
      {WORKFLOWS.map((id) => {
        const selectable = available.has(id);
        const checked = value === id;
        const button = (
          <button
            data-tour={`workflow-${id}`}
            ref={(node) => { if (node) refs.current.set(id, node); else refs.current.delete(id); }}
            type="button"
            role="radio"
            aria-checked={checked}
            disabled={disabled || !selectable}
            tabIndex={id === focusable ? 0 : -1}
            onClick={() => onChange(id)}
            onKeyDown={(event) => {
              const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
              if (step) { event.preventDefault(); move(id, step); return; }
              if (event.key === "Home" || event.key === "End") {
                event.preventDefault();
                const target = event.key === "Home" ? options[0] : options[options.length - 1];
                if (target) { onChange(target); refs.current.get(target)?.focus(); }
              }
            }}
            className={cn(
              "group/workflow relative flex h-9 shrink-0 items-center rounded-lg px-2.5 text-[13px] font-semibold transition-colors duration-200 disabled:pointer-events-none disabled:opacity-50",
              checked ? "bg-background text-foreground dark:bg-foreground/10" : "text-muted-foreground hover:bg-foreground/[0.05] hover:text-foreground",
            )}
          >
            <WorkflowIcon id={id} large className="size-5 shrink-0" />
            {/* The name's column opens first, then the name fades in. */}
            <span className="grid grid-cols-[0fr] transition-[grid-template-columns] duration-200 ease-out group-aria-checked/workflow:grid-cols-[1fr] motion-reduce:transition-none">
              <span className="min-w-0 overflow-hidden whitespace-nowrap opacity-0 transition-opacity duration-100 group-aria-checked/workflow:opacity-100 group-aria-checked/workflow:delay-100 group-aria-checked/workflow:duration-300 motion-reduce:transition-none">
                <span className="block pl-2 pr-0.5">{t(`workflows.${id}.label`)}</span>
              </span>
            </span>
            <span className="sr-only">{t(`workflows.${id}.hint`)}</span>
          </button>
        );
        return (
          <Tooltip key={id} disableHoverableContent>
            <TooltipTrigger asChild>{button}</TooltipTrigger>
            <TooltipContent side="top" sideOffset={6} className="max-w-80 text-pretty">
              <span className="block font-semibold">{t(`workflows.${id}.label`)}</span>
              <span className="block opacity-70">{t(`workflows.${id}.hint`)}</span>
            </TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
}

const WORKFLOW_ICONS: Record<Workflow, Icon> = {
  highlights: HighlightsIcon, series: SeriesPartsIcon, topic: TopicIcon, recap: RecapIcon, trailer: TrailerIcon,
};

/** Each workflow's icon, the same one everywhere. */
export function WorkflowIcon({ id, ...props }: { id: Workflow } & IconProps) {
  const Glyph = WORKFLOW_ICONS[id];
  return <Glyph aria-hidden {...props} />;
}
