"use client";

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { ExternalIcon } from "@/components/icons";

import { PAGE, PageHeader, SECTION_TITLE, tabClass } from "@/components/app/page";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { ViewsChart, type DailyViews } from "@/components/views-chart";
import { intlLocale } from "@/i18n/config";
import { useSocialAccess } from "@/hooks/use-social-access";
import { useSession } from "@/lib/auth-client";
import { timeAgo } from "@/lib/generations";
import { cn } from "@/lib/utils";
import {
  PROVIDER_LABELS,
  formatMetric,
  formatPercent,
  type PerformanceSummary,
} from "@/lib/social";

const SECTION_HEADING = cn(SECTION_TITLE, "mb-3");
const TABLE_HEAD = "text-left text-xs text-muted-foreground";

function sum(values: (number | null)[]): number {
  return values.reduce<number>((total, value) => total + (value ?? 0), 0);
}

function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-[13px] text-muted-foreground">{label}</p>
      <p className="mt-1 font-display text-3xl font-[620] tracking-[-0.04em] tabular-nums">{value}</p>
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
        <h2 className="font-display text-lg font-semibold tracking-tight">{t("dailyViews")}</h2>
        <ToggleGroup
          type="single"
          size="sm"
          spacing={0.5}
          value={String(range)}
          onValueChange={(value) => value && setRange(Number(value) as (typeof RANGES)[number])}
          aria-label={t("timeRange")}
        >
          {RANGES.map((option) => (
            <ToggleGroupItem key={option} value={String(option)} className={cn(tabClass(option === range), "min-w-0 shadow-none data-[state=on]:bg-foreground/[0.06] data-[state=on]:text-foreground")}>
              {t("range", { count: option })}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      <div>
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
  const dateFormat = new Intl.DateTimeFormat(intlLocale(locale), { dateStyle: "medium" });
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
      <PageHeader
        tour="analytics-header"
        className="mb-10"
        title={t("title")}
        // Once there are results, what they do for clip selection says more than the introduction.
        description={!performance || performance.total_published === 0
          ? t("intro")
          : performance.personalization_active
            ? t.rich("personalOn", { count: performance.measured_posts, strong: (chunks) => <span className="font-medium">{chunks}</span> })
            : t("personalOff", { min: performance.min_posts_for_personalization, count: performance.measured_posts })}
      />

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
        <div className="py-12 text-center text-sm text-muted-foreground">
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
        <div className="space-y-14">
          <section className="grid grid-cols-2 gap-x-6 gap-y-8 sm:grid-cols-4">
            <StatTile label={t("publishedClips")} value={formatMetric(performance.total_published)} />
            <StatTile label={t("views")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_views)))} />
            <StatTile label={t("likes")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_likes)))} />
            <StatTile label={t("comments")} value={formatMetric(sum(performance.by_provider.map((row) => row.total_comments)))} />
          </section>

          <ViewsSection key={session.user.id} userId={session.user.id} />

          <div className="grid gap-x-16 gap-y-14 lg:grid-cols-2">
          {performance.top_posts.length > 0 && (
            <section>
              <h2 className={SECTION_HEADING}>{t("topClips")}</h2>
              <div className="-mx-4">
                {performance.top_posts.map((post) => (
                  <div key={post.id} className="flex items-center gap-3 rounded-xl px-4 py-3 text-sm transition-colors hover:bg-muted">
                    <div className="min-w-0 flex-1">
                      {post.task_id ? (
                        <Link href={`/tasks/${post.task_id}`} className="block truncate font-medium hover:underline underline-offset-4">
                          {post.hook_title || post.title || t("untitled")}
                        </Link>
                      ) : (
                        <p className="truncate font-medium">{post.hook_title || post.title || t("untitled")}</p>
                      )}
                      <p className="truncate text-xs text-muted-foreground">
                        {[
                          PROVIDER_LABELS[post.provider] ?? post.provider,
                          post.published_at && dateFormat.format(new Date(post.published_at)),
                          // YouTube figures always say how old they are; "By platform" says it for the rest.
                          post.provider === "youtube" && post.last_metrics_at && t("updated", { ago: timeAgo(post.last_metrics_at, locale) }),
                        ].filter(Boolean).join(" · ")}
                      </p>
                    </div>
                    <span className="shrink-0 tabular-nums font-semibold">
                      {t("viewCount", { count: post.metrics?.views ?? 0, formatted: formatMetric(post.metrics?.views) })}
                    </span>
                    {post.external_url && (
                      <Button asChild size="icon" variant="ghost" className="size-8 text-muted-foreground">
                        <a href={post.external_url} target="_blank" rel="noreferrer" aria-label={t("openPost")}>
                          <ExternalIcon className="size-4" />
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
              <div className="-mx-3 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className={TABLE_HEAD}>
                    <tr>
                      <th className="px-3 py-2 font-medium"><span className="sr-only">{t("platform")}</span></th>
                      <th className="px-3 py-2 font-medium text-right">{t("posts")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("views")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("avgViews")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("likes")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("comments")}</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {performance.by_provider.map((row) => (
                      <tr key={row.provider} className="transition-colors hover:bg-muted">
                        <td className="px-3 py-3">
                          {PROVIDER_LABELS[row.provider] ?? row.provider}
                          {row.last_refreshed_at && (
                            <span className="block text-xs text-muted-foreground" data-testid={`stats-updated-${row.provider}`}>
                              {t("updated", { ago: timeAgo(row.last_refreshed_at, locale) })}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right">{row.posts}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.total_views)}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.avg_views)}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.total_likes)}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.total_comments)}</td>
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
              <div className="-mx-3 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className={TABLE_HEAD}>
                    <tr>
                      <th className="px-3 py-2 font-medium"><span className="sr-only">{t("hook")}</span></th>
                      <th className="px-3 py-2 font-medium text-right">{t("posts")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("medianViews")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("engagement")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("predicted")}</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {performance.by_hook_type.map((row) => (
                      <tr key={row.hook_type} className="transition-colors hover:bg-muted">
                        <td className="px-3 py-3 capitalize">{row.hook_type}</td>
                        <td className="px-3 py-3 text-right">{row.posts}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.median_views)}</td>
                        <td className="px-3 py-3 text-right">{formatPercent(row.avg_engagement_rate)}</td>
                        <td className="px-3 py-3 text-right">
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
              <div className="-mx-3 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className={TABLE_HEAD}>
                    <tr>
                      <th className="px-3 py-2 font-medium"><span className="sr-only">{t("byLength")}</span></th>
                      <th className="px-3 py-2 font-medium text-right">{t("posts")}</th>
                      <th className="px-3 py-2 font-medium text-right">{t("avgViews")}</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {performance.by_duration.map((row) => (
                      <tr key={row.bucket} className="transition-colors hover:bg-muted">
                        <td className="px-3 py-3">{
                          row.bucket === "under_20s" || row.bucket === "20_to_35s" || row.bucket === "35_to_50s" || row.bucket === "over_50s"
                            ? t(`duration.${row.bucket}`)
                            : row.bucket
                        }</td>
                        <td className="px-3 py-3 text-right">{row.posts}</td>
                        <td className="px-3 py-3 text-right">{formatMetric(row.avg_views)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
          </div>
        </div>
      )}
    </main>
  );
}
