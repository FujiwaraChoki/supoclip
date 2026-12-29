"use client";

import { removeTaskDrafts } from "@/lib/editor/draft-cache";
import { useCallback, useEffect, useMemo, useState, useRef } from "react";
import { useTranslations } from "next-intl";
import { ACTIVE_TASK_STATUSES, RETRYABLE_TASK_STATUSES } from "@/components/app/status-badge";
import { PageLoading } from "@/components/app/page-state";
import { Button } from "@/components/ui/button";

import { Skeleton } from "@/components/ui/skeleton";
import { Input } from "@/components/ui/input";
import { PAGE, PageHeader, tabClass } from "@/components/app/page";
import { Kbd } from "@/components/ui/kbd";
import { GenerationCard } from "@/components/app/generation-card";
import { type GenerationSummary } from "@/lib/generations";
import { useGenerationLibrary } from "@/lib/queries/generations";
import { groupByOriginalVideo, type LibrarySort } from "@/lib/library-groups";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Checkbox } from "@/components/ui/checkbox";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipTrigger,
  TooltipContent,
} from "@/components/ui/tooltip";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useSession } from "@/lib/auth-client";
import { formatSupportMessage, parseApiError } from "@/lib/api-error";
import { cn } from "@/lib/utils";
import {
  AlertIcon, CloseIcon, LoadingIcon, PausedIcon, PlayIcon, RestartIcon, SearchIcon, SuccessIcon, TrashIcon,
} from "@/components/icons";
import Link from "next/link";

type Task = GenerationSummary;

type BatchAction = "cancel" | "retry" | "delete" | null;

async function buildSupportError(response: Response, fallbackMessage: string) {
  const parsed = await parseApiError(response, fallbackMessage);
  return formatSupportMessage(parsed);
}

export default function ListPage() {
  const t = useTranslations("library");
  const { data: session, isPending } = useSession();
  const generations = useGenerationLibrary(session?.user?.id);
  const pages = generations.data?.pages;
  // A task created while paging shifts later pages by one; never show it twice.
  const tasks: Task[] = useMemo(() => {
    const seen = new Set<string>();
    return (pages ?? []).flatMap((page) => page.generations).filter((task) => {
      if (seen.has(task.id)) return false;
      seen.add(task.id);
      return true;
    });
  }, [pages]);
  const totalCount = Math.max(pages?.[0]?.totalCount ?? 0, tasks.length);
  const paged = (pages?.length ?? 0) > 1 || generations.hasNextPage;
  const isLoading = generations.isLoading;
  // A failed background refresh keeps the last list on screen; only a failed first load shows an error.
  const error = !generations.data && generations.error
    ? generations.error.message || t("loadError")
    : null;
  const [selectedIds, setSelectedTaskIds] = useState<string[]>([]);
  const taskIdSet = useMemo(() => new Set(tasks.map((task) => task.id)), [tasks]);
  // Tasks that disappeared (deleted elsewhere) drop out of the selection.
  const selectedTaskIds = useMemo(
    () => selectedIds.filter((id) => taskIdSet.has(id)),
    [selectedIds, taskIdSet],
  );
  const selectedSet = useMemo(() => new Set(selectedTaskIds), [selectedTaskIds]);
  const [batchNotice, setBatchNotice] = useState<{
    tone: "success" | "error";
    message: string;
  } | null>(null);
  const [activeBatchAction, setActiveBatchAction] = useState<BatchAction>(null);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<"all" | "ready" | "active" | "attention">("all");
  const [sort, setSort] = useState<LibrarySort>("newest");
  const INITIAL_RENDER_BATCH = 25;
  const RENDER_BATCH_STEP = 25;
  const [renderLimit, setRenderLimit] = useState(INITIAL_RENDER_BATCH);
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (event.key === "/" && !target?.closest("input, textarea, select, [contenteditable=true]")) {
        event.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const refreshTasks = async () => {
    await generations.refetch({ throwOnError: true });
  };

  const { completedCount, activeCount, attentionCount } = useMemo(() => {
    let completed = 0;
    let active = 0;
    let attention = 0;
    for (const task of tasks) {
      if (task.status === "completed") completed += 1;
      if (ACTIVE_TASK_STATUSES.includes(task.status)) active += 1;
      if (RETRYABLE_TASK_STATUSES.includes(task.status)) attention += 1;
    }
    return { completedCount: completed, activeCount: active, attentionCount: attention };
  }, [tasks]);
  const { selectedTasks, cancelableCount, retryableCount } = useMemo(() => {
    if (selectedSet.size === 0) return { selectedTasks: [] as Task[], cancelableCount: 0, retryableCount: 0 };
    const selected: Task[] = [];
    let cancelable = 0;
    let retryable = 0;
    for (const task of tasks) {
      if (!selectedSet.has(task.id)) continue;
      selected.push(task);
      if (ACTIVE_TASK_STATUSES.includes(task.status)) cancelable += 1;
      if (RETRYABLE_TASK_STATUSES.includes(task.status)) retryable += 1;
    }
    return { selectedTasks: selected, cancelableCount: cancelable, retryableCount: retryable };
  }, [tasks, selectedSet]);
  const selectedCount = selectedTasks.length;
  const allVisibleSelected = tasks.length > 0 && selectedCount === tasks.length;
  const someSelected = selectedCount > 0 && !allVisibleSelected;

  const handleToggleTask = useCallback((taskId: string) => {
    setBatchNotice(null);
    setSelectedTaskIds((current) => {
      if (current.includes(taskId)) {
        return current.filter((id) => id !== taskId);
      }
      return [...current, taskId];
    });
  }, []);

  const handleToggleAllVisible = useCallback(() => {
    setBatchNotice(null);
    if (allVisibleSelected) {
      setSelectedTaskIds([]);
      return;
    }
    setSelectedTaskIds(tasks.map((task) => task.id));
  }, [allVisibleSelected, tasks]);

  const runBatchAction = async (
    action: Exclude<BatchAction, null>,
    targetTaskIds: string[],
    requestFactory: (taskId: string) => Promise<Response>,
    labels: {
      empty: string;
      fallback: string;
      success: (count: number) => string;
      partial: (successCount: number, failureCount: number, firstError: string) => string;
    },
  ) => {
    if (!session?.user?.id) return;

    if (targetTaskIds.length === 0) {
      setBatchNotice({ tone: "error", message: labels.empty });
      return;
    }

    setActiveBatchAction(action);
    setBatchNotice(null);

    const results = await Promise.allSettled(
      targetTaskIds.map(async (taskId) => {
        const response = await requestFactory(taskId);
        if (!response.ok) {
          throw new Error(await buildSupportError(response, labels.fallback));
        }
        return taskId;
      }),
    );

    const fulfilled = results.filter(
      (result): result is PromiseFulfilledResult<string> => result.status === "fulfilled",
    );
    const rejected = results.filter(
      (result): result is PromiseRejectedResult => result.status === "rejected",
    );

    try {
      if (fulfilled.length > 0) await refreshTasks();

      if (rejected.length === 0) {
        setBatchNotice({ tone: "success", message: labels.success(fulfilled.length) });
      } else {
        const firstFailure = rejected[0]?.reason;
        const firstError =
          firstFailure instanceof Error
            ? firstFailure.message
            : typeof firstFailure === "string"
              ? firstFailure
              : labels.fallback;
        setBatchNotice({
          tone: "error",
          message: labels.partial(fulfilled.length, rejected.length, firstError),
        });
      }
    } catch (refreshError) {
      console.error("Error refreshing task list:", refreshError);
      setBatchNotice({
        tone: "error",
        message:
          refreshError instanceof Error
            ? refreshError.message
            : t("refreshError"),
      });
    } finally {
      setActiveBatchAction(null);
    }
  };

  const handleCancelSelected = async () => {
    const targetTaskIds = selectedTasks
      .filter((task) => ACTIVE_TASK_STATUSES.includes(task.status))
      .map((task) => task.id);

    await runBatchAction(
      "cancel",
      targetTaskIds,
      (taskId) => fetch(`/api/tasks/${taskId}/cancel`, { method: "POST" }),
      {
        empty: t("cancel.empty"),
        fallback: t("cancel.fallback"),
        success: (count) => t("cancel.success", { count }),
        partial: (s, f, err) => t("cancel.partial", { success: s, failed: f, error: err }),
      },
    );
  };

  const handleRetrySelected = async () => {
    const targetTaskIds = selectedTasks
      .filter((task) => RETRYABLE_TASK_STATUSES.includes(task.status))
      .map((task) => task.id);

    await runBatchAction(
      "retry",
      targetTaskIds,
      (taskId) => fetch(`/api/tasks/${taskId}/resume`, { method: "POST" }),
      {
        empty: t("retry.empty"),
        fallback: t("retry.fallback"),
        success: (count) => t("retry.success", { count }),
        partial: (s, f, err) => t("retry.partial", { success: s, failed: f, error: err }),
      },
    );
  };

  const handleDeleteSelected = async () => {
    const targetTaskIds = [...selectedTaskIds];

    await runBatchAction(
      "delete",
      targetTaskIds,
      async (taskId) => {
        const response = await fetch(`/api/tasks/${taskId}`, { method: "DELETE" });
        if (response.ok) removeTaskDrafts(taskId);
        return response;
      },
      {
        empty: t("delete.empty"),
        fallback: t("delete.fallback"),
        success: (count) => t("delete.success", { count }),
        partial: (s, f, err) => t("delete.partial", { success: s, failed: f, error: err }),
      },
    );

    setShowDeleteDialog(false);
  };

  const query = search.trim().toLowerCase();
  const searchableTasks = useMemo(
    () => tasks.map((task) => ({ task, titleLower: (task.source_title ?? "").toLowerCase() })),
    [tasks],
  );
  const visibleTasks = useMemo(() => {
    const out: Task[] = [];
    for (const { task, titleLower } of searchableTasks) {
      if (query && !titleLower.includes(query)) continue;
      if (filter === "ready" && task.status !== "completed") continue;
      if (filter === "active" && !ACTIVE_TASK_STATUSES.includes(task.status)) continue;
      if (filter === "attention" && !RETRYABLE_TASK_STATUSES.includes(task.status)) continue;
      out.push(task);
    }
    return out;
  }, [searchableTasks, query, filter]);
  const videoGroups = useMemo(
    () => (sort === "video" ? groupByOriginalVideo(visibleTasks) : null),
    [sort, visibleTasks],
  );
  // Reset progressive render window when query/filter/sort changes so large libraries stay instant on tab switches.
  useEffect(() => {
    setRenderLimit(INITIAL_RENDER_BATCH);
  }, [query, filter, sort]);
  const supportsObserver = typeof IntersectionObserver !== "undefined";
  const hasMoreRendered = supportsObserver && visibleTasks.length > renderLimit;
  useEffect(() => {
    if (!hasMoreRendered || typeof IntersectionObserver === "undefined") return;
    const node = loadMoreRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setRenderLimit((current) => Math.min(visibleTasks.length, current + RENDER_BATCH_STEP));
        }
      },
      { rootMargin: "600px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasMoreRendered, renderLimit, visibleTasks.length]);
  const displayedTasks = useMemo(
    () => (hasMoreRendered ? visibleTasks.slice(0, renderLimit) : visibleTasks),
    [hasMoreRendered, renderLimit, visibleTasks],
  );
  const displayedVideoGroups = useMemo(() => {
    if (!videoGroups) return null;
    if (!hasMoreRendered) return videoGroups;
    const limited: typeof videoGroups = [];
    let remaining = renderLimit;
    for (const group of videoGroups) {
      if (remaining <= 0) break;
      if (group.tasks.length <= remaining) {
        limited.push(group);
        remaining -= group.tasks.length;
      } else {
        limited.push({ ...group, tasks: group.tasks.slice(0, remaining) });
        remaining = 0;
      }
    }
    return limited;
  }, [hasMoreRendered, renderLimit, videoGroups]);

  /* ── Loading / Auth gates ─────────────────────────────────── */

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="min-h-screen bg-background">
        <div className="max-w-4xl mx-auto px-4 py-24 text-center">
          <h1 className="text-3xl font-bold text-foreground mb-4">{t("signInTitle")}</h1>
          <p className="text-muted-foreground mb-8">
            {t("signInBody")}
          </p>
          <Link href="/sign-in">
            <Button size="lg">{t("signIn")}</Button>
          </Link>
        </div>
      </div>
    );
  }

  /* ── Main render ──────────────────────────────────────────── */

  const filters: { id: typeof filter; label: string; count: number }[] = [
    { id: "all", label: t("filters.all"), count: tasks.length },
    { id: "ready", label: t("filters.ready"), count: completedCount },
    { id: "active", label: t("filters.active"), count: activeCount },
    { id: "attention", label: t("filters.attention"), count: attentionCount },
  ];
  // A filter that shows nothing, or everything, does nothing; it stays only while it is the one picked.
  const usefulFilters = filters.filter((item) => item.id === "all" || item.id === filter || (item.count > 0 && item.count < tasks.length));
  const shownFilters = usefulFilters.length > 1 ? usefulFilters : [];

  const selectionDisabled = activeBatchAction !== null;
  const renderGenerationGrid = (items: Task[]) => (
    <div className="grid grid-cols-2 gap-x-4 gap-y-7 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
      {items.map((task) => (
        <GenerationCard
          key={task.id}
          generation={task}
          selected={selectedSet.has(task.id)}
          onToggleId={handleToggleTask}
          selectionDisabled={selectionDisabled}
        />
      ))}
    </div>
  );

  return (
    <main className={cn(PAGE, selectedCount > 0 && "pb-32")}>
      <PageHeader
        tour="library-header"
        title={t("title")}
        description={t("summary", { count: totalCount })}
        actions={
          <div className="relative w-full sm:w-60">
            <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              ref={searchRef}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder={t("searchPlaceholder")}
              aria-label={t("searchLabel")}
              className="h-9 pl-8 pr-8 sm:h-8 md:text-[13px]"
            />
            <Kbd className="absolute right-2 top-1/2 -translate-y-1/2 bg-transparent">/</Kbd>
          </div>
        }
      />

      {!isLoading && !error && tasks.length > 0 && (
        <div className="mt-5 flex flex-wrap items-center gap-x-3 gap-y-2">
          {shownFilters.length > 0 && <div className="scrollbar-none -m-1 flex items-center gap-0.5 overflow-x-auto p-1" role="tablist" aria-label={t("filterLabel")}>
            {shownFilters.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={filter === item.id}
                onClick={() => setFilter(item.id)}
                className={tabClass(filter === item.id)}
              >
                {item.label}
                {/* The page header already counts everything. */}
                {item.id !== "all" && <span className={cn("tabular-nums", filter === item.id ? "opacity-85" : "text-muted-foreground")}>{item.count}</span>}
              </button>
            ))}
          </div>}
          <div className={cn("inline-flex shrink-0 gap-0.5", shownFilters.length > 0 ? "lg:ml-auto" : "mr-auto")} role="tablist" aria-label={t("sortLabel")}>
            {(["newest", "video"] as const).map((value) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={sort === value}
                onClick={() => setSort(value)}
                className={tabClass(sort === value)}
              >
                {t(`sort.${value}`)}
              </button>
            ))}
          </div>
          {/* While something is selected, the bar below has this control. */}
          <div className={cn("hidden items-center gap-2 sm:flex", selectedCount > 0 && "invisible")}>
            <Checkbox
              id="select-all"
              className="border-muted-foreground/70"
              checked={allVisibleSelected ? true : someSelected ? "indeterminate" : false}
              onCheckedChange={handleToggleAllVisible}
              disabled={activeBatchAction !== null}
              aria-label={t("selectAllGenerations")}
            />
            <label htmlFor="select-all" className="cursor-pointer text-[13px] font-medium text-muted-foreground hover:text-foreground">
              {t("selectAll")}
            </label>
          </div>
        </div>
      )}

      {batchNotice && (
        <Alert className={cn("mt-6", batchNotice.tone === "success" ? "border-emerald-200 bg-emerald-50/50 dark:border-emerald-900/60 dark:bg-emerald-950/40" : "border-red-200 bg-red-50/50 dark:border-red-900/60 dark:bg-red-950/40")}>
          {batchNotice.tone === "success" ? <SuccessIcon className="h-4 w-4 text-emerald-600" /> : <AlertIcon className="h-4 w-4 text-red-600" />}
          <AlertDescription className="text-sm">{batchNotice.message}</AlertDescription>
        </Alert>
      )}

      <div data-tour="library-content" className="mt-6">
        {isLoading ? (
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
            {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="aspect-[3/4] rounded-xl" />)}
          </div>
        ) : error ? (
          <Alert>
            <AlertIcon className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : tasks.length === 0 ? (
          <div className="flex flex-col items-center px-6 py-20 text-center">
            <span className="flex size-14 items-center justify-center rounded-2xl bg-muted"><PlayIcon className="size-7 text-muted-foreground" /></span>
            <h2 className="mt-4 text-lg font-semibold">{t("emptyTitle")}</h2>
            <p className="mt-1 max-w-sm text-sm text-muted-foreground">{t("emptyBody")}</p>
            <Button asChild className="mt-6"><Link href="/">{t("create")}</Link></Button>
          </div>
        ) : visibleTasks.length === 0 ? (
          <p className="px-6 py-16 text-center text-sm text-muted-foreground">
            {query ? t("noQuery", { query: search.trim() }) : t("noFilter")}
          </p>
        ) : displayedVideoGroups ? (
          <div className="space-y-8">
            {displayedVideoGroups.map((group) => (
              <section key={group.key}>
                <h2 className="mb-3 truncate font-display text-lg font-semibold tracking-tight">{group.title}</h2>
                {renderGenerationGrid(group.tasks)}
              </section>
            ))}
          </div>
        ) : (
          renderGenerationGrid(displayedTasks)
        )}
        {hasMoreRendered && <div ref={loadMoreRef} aria-hidden className="h-4" />}
      </div>

      {!isLoading && !error && paged && (
        <div className="mt-10 flex flex-col items-center gap-3">
          <p className="text-xs tabular-nums text-muted-foreground">
            {t("showing", { shown: tasks.length, total: totalCount })}
          </p>
          {generations.isFetchNextPageError && (
            <p className="text-xs text-red-600">{t("loadMoreError")}</p>
          )}
          {generations.hasNextPage && (
            <Button
              variant="outline"
              size="sm"
              className="rounded-lg"
              onClick={() => void generations.fetchNextPage()}
              disabled={generations.isFetchingNextPage}
            >
              {generations.isFetchingNextPage && <LoadingIcon className="size-4 animate-spin" />}
              {generations.isFetchingNextPage ? t("loadingMore") : t("loadMore")}
            </Button>
          )}
        </div>
      )}

      {/* ── Floating batch command bar ────────────────────────── */}
      {selectedCount > 0 && (
        <div
          data-batch-actions
          className="fixed inset-x-0 bottom-[calc(4rem+var(--activity-bar,0rem)+env(safe-area-inset-bottom))] z-50 flex justify-center px-4 pb-4 pointer-events-none md:bottom-0 md:pb-6 md:pl-64"
          style={{ animation: "command-bar-in 0.25s cubic-bezier(0.16, 1, 0.3, 1) both" }}
        >
          <div
            className="pointer-events-auto flex items-center gap-1 rounded-2xl bg-neutral-950 px-2 py-2 shadow-2xl dark:bg-neutral-800"
            style={{ animation: "command-bar-pulse 3s ease-in-out infinite" }}
          >
            {/* Select all checkbox */}
            <div className="flex items-center gap-2.5 pl-1 pr-1 sm:pl-2 sm:pr-3">
              <Checkbox
                checked={allVisibleSelected ? true : someSelected ? "indeterminate" : false}
                onCheckedChange={handleToggleAllVisible}
                disabled={activeBatchAction !== null}
                aria-label={t("selectAll")}
                className="border-stone-600 data-[state=checked]:bg-white data-[state=checked]:text-stone-950 data-[state=checked]:border-white data-[state=indeterminate]:bg-stone-500 data-[state=indeterminate]:border-stone-500"
              />
              <span className="text-sm font-medium text-white tabular-nums">
                {selectedCount}
                <span className="ml-0.5 text-stone-300 max-[360px]:sr-only">
                  {" "}{t("selected")}
                </span>
              </span>
            </div>

            <Separator orientation="vertical" className="h-6 bg-stone-700 dark:bg-stone-600" />

            {/* Action buttons */}
            <div className="flex items-center gap-0.5 px-1">
              {(cancelableCount > 0 || activeBatchAction === "cancel") && <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void handleCancelSelected()}
                    disabled={cancelableCount === 0 || activeBatchAction !== null}
                    className="text-stone-300 hover:text-white hover:bg-stone-800 disabled:text-stone-600 disabled:hover:bg-transparent dark:hover:bg-stone-700 dark:disabled:text-stone-500"
                  >
                    {activeBatchAction === "cancel" ? (
                      <LoadingIcon className="w-4 h-4 animate-spin" />
                    ) : (
                      <PausedIcon className="w-4 h-4" />
                    )}
                    <span className="sr-only lg:not-sr-only">{t("cancel.action")}</span>
                    {cancelableCount > 0 && (
                      <span className="text-xs text-stone-500 dark:text-stone-400">{cancelableCount}</span>
                    )}
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="top" sideOffset={8}>
                  {t("cancel.tooltip", { count: cancelableCount })}
                </TooltipContent>
              </Tooltip>}

              {(retryableCount > 0 || activeBatchAction === "retry") && <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void handleRetrySelected()}
                    disabled={retryableCount === 0 || activeBatchAction !== null}
                    className="text-stone-300 hover:text-white hover:bg-stone-800 disabled:text-stone-600 disabled:hover:bg-transparent dark:hover:bg-stone-700 dark:disabled:text-stone-500"
                  >
                    {activeBatchAction === "retry" ? (
                      <LoadingIcon className="w-4 h-4 animate-spin" />
                    ) : (
                      <RestartIcon className="w-4 h-4" />
                    )}
                    <span className="sr-only lg:not-sr-only">{t("retry.action")}</span>
                    {retryableCount > 0 && (
                      <span className="text-xs text-stone-500 dark:text-stone-400">{retryableCount}</span>
                    )}
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="top" sideOffset={8}>
                  {t("retry.tooltip", { count: retryableCount })}
                </TooltipContent>
              </Tooltip>}

              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setShowDeleteDialog(true)}
                    disabled={selectedCount === 0 || activeBatchAction !== null}
                    className="text-red-400 hover:text-red-300 hover:bg-red-950/50 disabled:text-stone-600 disabled:hover:bg-transparent dark:hover:bg-red-950/60 dark:disabled:text-stone-500"
                  >
                    {activeBatchAction === "delete" ? (
                      <LoadingIcon className="w-4 h-4 animate-spin" />
                    ) : (
                      <TrashIcon className="w-4 h-4" />
                    )}
                    <span className="sr-only lg:not-sr-only">{t("delete.action")}</span>
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="top" sideOffset={8}>
                  {t("delete.tooltip", { count: selectedCount })}
                </TooltipContent>
              </Tooltip>
            </div>

            <Separator orientation="vertical" className="h-6 bg-stone-700 dark:bg-stone-600" />

            {/* Clear selection */}
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => {
                    setSelectedTaskIds([]);
                    setBatchNotice(null);
                  }}
                  disabled={activeBatchAction !== null}
                  className="text-stone-400 hover:text-white hover:bg-stone-800 rounded-xl dark:hover:bg-stone-700"
                  aria-label={t("clearSelection")}
                >
                  <CloseIcon className="w-4 h-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="top" sideOffset={8}>
                {t("clearSelection")}
              </TooltipContent>
            </Tooltip>
          </div>
        </div>
      )}

      {/* ── Delete confirmation dialog ────────────────────────── */}
      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("delete.title", { count: selectedCount })}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("delete.description", { count: selectedCount })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={activeBatchAction === "delete"}>{t("cancelDialog")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => void handleDeleteSelected()}
              disabled={activeBatchAction === "delete" || selectedCount === 0}
              className="bg-red-600 hover:bg-red-700"
            >
              {activeBatchAction === "delete" ? (
                <>
                  <LoadingIcon className="w-4 h-4 animate-spin" />
                  {t("delete.pending")}
                </>
              ) : (
                t("delete.action")
              )}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </main>
  );
}
