"use client";

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { SocialProviderIcon } from "@/components/social-provider-icon";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { ViewsChart, type DailyViews } from "@/components/views-chart";
import { useSocialAccess } from "@/hooks/use-social-access";
import { useSession } from "@/lib/auth-client";
import { timeAgo } from "@/lib/generations";
import { cn } from "@/lib/utils";
import {
  PROVIDER_LABELS,
  formatDateTime,
  formatMetric,
  formatPercent,
  type PerformanceSummary,
} from "@/lib/social";

const SECTION_HEADING = "mb-3 text-sm font-medium uppercase tracking-wide text-muted-foreground";
const TABLE_HEAD = "bg-muted/50 text-left text-xs text-muted-foreground";
const PAGE = "mx-auto w-full max-w-3xl px-4 py-8 sm:px-8 md:py-10";

function sum(values: (number | null)[]): number {
  return values.reduce<number>((total, value) => total + (value ?? 0), 0);
}

function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border bg-background p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
    </div>
  );
}

interface ViewsTimeseries {
  days: DailyViews[];
  measured_days: number;
  min_days: number;
}

const RANGES = [7, 30, 90] as const;

const analyticsKeys = {
  performance: (userId: string) => ["social-performance", userId] as const,
  timeseries: (userId: string, days: number) => ["social-performance", userId, "timeseries", days] as const,
};

function ViewsSection({ userId }: { userId: string }) {
  const t = useTranslations("analytics");
  const [range, setRange] = useState<(typeof RANGES)[number]>(30);
  // The last chart stays up while another range loads, and when that range fails to load.
  const { data } = useQuery({
    queryKey: analyticsKeys.timeseries(userId, range),
    queryFn: async () => {
      const response = await fetch(`/api/social/performance/timeseries?days=${range}`, { cache: "no-store" });
      if (!response.ok) throw new Error(`Timeseries request failed (${response.status})`);
      return (await response.json()) as ViewsTimeseries;
    },
    placeholderData: keepPreviousData,
  });
  const [lastSeries, setLastSeries] = useState<ViewsTimeseries | null>(null);
  if (data && data !== lastSeries) setLastSeries(data);
  const series = data ?? lastSeries;

  return (
    <section>
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="text-sm font-medium uppercase tracking-wide text-muted-foreground">{t("dailyViews")}</h2>
        <ToggleGroup
          type="single"
          size="sm"
          variant="outline"
          value={String(range)}
          onValueChange={(value) => value && setRange(Number(value) as (typeof RANGES)[number])}
          aria-label={t("timeRange")}
        >
          {RANGES.map((option) => (
            <ToggleGroupItem key={option} value={String(option)} className="px-2.5 text-xs">
              {t("range", { count: option })}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      <div className="rounded-xl border bg-background p-4">
        {!series ? (
          <Skeleton className="h-[200px] w-full" />
        ) : series.measured_days < series.min_days ? (
          <p className="py-10 text-center text-sm text-muted-foreground">
            {t("chartWaiting", { min: series.min_days, measured: series.measured_days })}
          </p>
        ) : (
          <ViewsChart days={series.days} />
        )}
      </div>
    </section>
  );
}

export default function AnalyticsPage() {
  const t = useTranslations("analytics");
  const locale = useLocale();
  const { data: session, isPending } = useSession();
  const socialAccess = useSocialAccess(Boolean(session?.user?.id));
  const userId = session?.user?.id;

  const performanceQuery = useQuery({
    queryKey: analyticsKeys.performance(userId ?? ""),
    queryFn: async () => {
      const response = await fetch("/api/social/performance", { cache: "no-store" });
      if (!response.ok) throw new Error(t("loadError"));
      return (await response.json()) as PerformanceSummary;
    },
    enabled: Boolean(userId && socialAccess),
  });
  const performance = performanceQuery.data ?? null;
  // A failed background refresh keeps the figures already on screen.
  const error = performanceQuery.error && !performance
    ? performanceQuery.error.message || t("loadError")
    : null;

  if (isPending) {
    return (
      <main className={PAGE}>
        <Skeleton className="h-64 w-full" />
      </main>
    );
  }

  if (!session?.user) {
    return (
      <main className="mx-auto max-w-md px-4 py-24 text-center">
        <p className="mb-4 text-muted-foreground">{t("signInBody")}</p>
        <Link href="/sign-in">
          <Button>{t("signIn")}</Button>
        </Link>
      </main>
    );
  }

  return (
    <main className={PAGE}>
      <div data-tour="analytics-header" className="mb-8">
        <h1 className="font-display text-3xl font-bold tracking-tight">{t("title")}</h1>
        <p className="mt-2 text-muted-foreground">
          {t("intro")}
        </p>
      </div>

      {socialAccess === false ? (
        <p className="text-sm text-muted-foreground">
          {t("unavailable")}
        </p>
      ) : error ? (
        <p className="text-sm text-destructive">{error}</p>
      ) : !performance ? (
        <div className="space-y-4">
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : performance.total_published === 0 ? (
        <div className="rounded-xl border border-dashed p-8 text-center text-sm text-muted-foreground">
          <p>{t("emptyTitle")}</p>
          <p className="mt-1">
            {t.rich("emptyBody", {
              social: (chunks) => (
                <Link href="/settings/social" className="font-medium text-foreground underline underline-offset-4">
                  {chunks}
                </Link>
              ),
            })}
          </p>
        </div>
      ) : (
        <div className="space-y-10">
          <section className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatTile label={t("publishedClips")} value={formatMetric(performance.total_published)} />
            <StatTile label={t("views")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_views)))} />
            <StatTile label={t("likes")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_likes)))} />
            <StatTile label={t("comments")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_comments)))} />
          </section>

          <ViewsSection key={session.user.id} userId={session.user.id} />

          <section className="rounded-xl border bg-muted/50 p-4 text-sm">
            {performance.personalization_active ? (
              <p>
                {t.rich("personalOn", {
                  count: performance.measured_posts,
                  strong: (chunks) => <span className="font-medium">{chunks}</span>,
                })}
              </p>
            ) : (
              <p className="text-muted-foreground">
                {t("personalOff", { min: performance.min_posts_for_personalization, count: performance.measured_posts })}
              </p>
            )}
          </section>

          {performance.top_posts.length > 0 && (
            <section>
              <h2 className={SECTION_HEADING}>{t("topClips")}</h2>
              <div className="divide-y rounded-xl border bg-background">
                {performance.top_posts.map((post) => (
                  <div key={post.id} className="flex items-center gap-3 px-4 py-3 text-sm">
                    <SocialProviderIcon provider={post.provider} href={post.external_url ?? undefined} className="text-muted-foreground" />
                    <div className="min-w-0 flex-1">
                      {post.task_id ? (
                        <Link href={`/tasks/${post.task_id}`} className="block truncate font-medium hover:underline underline-offset-4">
                          {post.hook_title || post.title || t("untitled")}
                        </Link>
                      ) : (
                        <p className="truncate font-medium">{post.hook_title || post.title || t("untitled")}</p>
                      )}
                      <p className="truncate text-xs text-muted-foreground">
                        {post.hook_type ? t("hookMeta", { hook: post.hook_type }) : ""}
                        {formatDateTime(post.published_at)}
                        {post.last_metrics_at && ` · ${t("updated", { ago: timeAgo(post.last_metrics_at, locale) })}`}
                      </p>
                    </div>
                    <span className="shrink-0 tabular-nums font-semibold">
                      {t("viewCount", { count: post.metrics?.views ?? 0, formatted: formatMetric(post.metrics?.views) })}
                    </span>
                    {post.external_url && (
                      <Button asChild size="icon" variant="ghost" className="size-8 text-muted-foreground">
                        <a href={post.external_url} target="_blank" rel="noreferrer" aria-label={t("openPost")}>
                          <ExternalLink className="size-4" />
                        </a>
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {performance.by_provider.length > 0 && (
            <section>
              <h2 className={SECTION_HEADING}>{t("byPlatform")}</h2>
              <div className="overflow-x-auto rounded-xl border bg-background">
                <table className="w-full text-sm">
                  <thead className={TABLE_HEAD}>
                    <tr>
                      <th className="px-3 py-2 font-medium">{t("platform")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("posts")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("views")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("avgViews")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("likes")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("comments")}</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {performance.by_provider.map((row) => (
                      <tr key={row.provider} className="border-t">
                        <td className="px-3 py-2">
                          <span className="flex items-center gap-2">
                            <SocialProviderIcon provider={row.provider} className="size-3.5" labelled />
                            {PROVIDER_LABELS[row.provider] ?? row.provider}
                          </span>
                          {row.last_refreshed_at && (
                            <span className="block pl-5.5 text-xs text-muted-foreground" data-testid={`stats-updated-${row.provider}`}>
                              {t("updated", { ago: timeAgo(row.last_refreshed_at, locale) })}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right">{row.posts}</td>
                        <td className="px-3 py-2 text-right">{formatMetric(row.total_views)}</td>
                        <td className="px-3 py-2 text-right">{formatMetric(row.avg_views)}</td>
                        <td className="px-3 py-2 text-right">{formatMetric(row.total_likes)}</td>
                        <td className="px-3 py-2 text-right">{formatMetric(row.total_comments)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {performance.by_hook_type.length > 0 && (
            <section>
              <h2 className={SECTION_HEADING}>{t("byHook")}</h2>
              <div className="overflow-x-auto rounded-xl border bg-background">
                <table className="w-full text-sm">
                  <thead className={TABLE_HEAD}>
                    <tr>
                      <th className="px-3 py-2 font-medium">{t("hook")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("posts")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("medianViews")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("engagement")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("predicted")}</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {performance.by_hook_type.map((row) => (
                      <tr key={row.hook_type} className="border-t">
                        <td className="px-3 py-2 capitalize">{row.hook_type}</td>
                        <td className="px-3 py-2 text-right">{row.posts}</td>
                        <td className="px-3 py-2 text-right">{formatMetric(row.median_views)}</td>
                        <td className="px-3 py-2 text-right">{formatPercent(row.avg_engagement_rate)}</td>
                        <td className="px-3 py-2 text-right">
                          {row.avg_predicted_score === null ? "—" : Math.round(row.avg_predicted_score)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {performance.by_duration.length > 0 && (
            <section>
              <h2 className={SECTION_HEADING}>{t("byLength")}</h2>
              <div className={cn("grid gap-3", performance.by_duration.length > 2 ? "sm:grid-cols-4" : "sm:grid-cols-2")}>
                {performance.by_duration.map((row) => (
                  <div key={row.bucket} className="rounded-xl border bg-background p-4">
                    <p className="text-xs text-muted-foreground">{
                      row.bucket === "under_20s" || row.bucket === "20_to_35s" || row.bucket === "35_to_50s" || row.bucket === "over_50s"
                        ? t(`duration.${row.bucket}`)
                        : row.bucket
                    }</p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums">{formatMetric(row.avg_views)}</p>
                    <p className="text-xs text-muted-foreground">
                      {t("avgViewsPosts", { count: row.posts })}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </main>
  );
}
