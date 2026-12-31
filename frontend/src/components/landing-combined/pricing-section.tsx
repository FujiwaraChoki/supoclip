"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import {
  ArrowRightIcon, CheckIcon, ClockIcon, ExternalIcon, GithubIcon, InfoIcon, MinusIcon, PlusIcon,
} from "@/components/icons";

import { BillingIntervalToggle, ComingSoonTag, useBillingPlanText } from "@/components/billing/upgrade-prompt";
import { useActiveSale } from "@/components/marketing/sale";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  annualFullPrice,
  annualMonthlyEquivalent,
  annualMonthsFree,
  billingPlanMessageKey,
  calculateTeamPricing,
  formatCurrencyAmount,
  getPublicBillingPlans,
  getTeamBillingConfig,
  MAX_TEAM_SEATS,
  planPrice,
  socialPublishingStage,
  type BillingInterval,
} from "@/lib/billing-plans";
import { SELF_HOSTING_GUIDE_HREF } from "@/lib/marketing-links";
import { saleApplies, salePrice, SALE_MONTHLY_MONTHS, type Sale } from "@/lib/sale";
import { GITHUB_URL, HOSTED_APP_URL } from "@/lib/site";
import { cn } from "@/lib/utils";
import { CTA, Heading, SECTION } from "./kit";

type Translate = (key: string, values?: Record<string, string | number>) => string;

const PRICING_EXAMPLE_VIDEO_MINUTES = 30;

function getPlans(
  t: Translate,
  tCommon: Translate,
  interval: BillingInterval,
  planText: ReturnType<typeof useBillingPlanText>,
  sale: Sale | null = null,
) {
  // The landing page states which platforms scheduling reaches, so it swaps the
  // generic billing line for YouTube + TikTok (live) and Instagram (soon).
  const showScheduling = socialPublishingStage() !== "off";
  const genericScheduling = planText.t("highlights.scheduling");
  return [
    ...getPublicBillingPlans().map((plan) => {
      // The sale covers some intervals only: elsewhere the card keeps its price and hints at the sale.
      const onSale = sale !== null && saleApplies(sale, interval);
      const exampleVideos = Math.floor(plan.minuteLimit / PRICING_EXAMPLE_VIDEO_MINUTES);
      const scheduling = plan.scheduling && showScheduling;
      return {
        id: plan.id,
        name: tCommon(`plans.${billingPlanMessageKey(plan.id)}`),
        // On sale, the regular price is struck through and the note says how long the sale price lasts.
        price: `$${onSale && sale ? salePrice(planPrice(plan, interval), sale) : planPrice(plan, interval)}`,
        originalPrice: onSale
          ? `$${planPrice(plan, interval)}`
          : interval === "year" && annualMonthsFree(plan) > 0 ? `$${annualFullPrice(plan)}` : null,
        period: interval === "year" ? t("pricing.period.year") : t("pricing.period.month"),
        note: onSale && sale
          ? interval === "year"
            ? t("sale.noteYearly", { percent: sale.percentOff, price: planPrice(plan, interval) })
            : t("sale.noteMonthly", { percent: sale.percentOff, months: SALE_MONTHLY_MONTHS, price: planPrice(plan, interval) })
          : interval === "year" ? t("pricing.billedYearly", { price: annualMonthlyEquivalent(plan) }) : null,
        saleBadge: sale ? t(onSale ? "sale.badge" : "sale.badgeYearly", { percent: sale.percentOff }) : null,
        onSale,
        soon: scheduling ? t("pricing.schedulingSoon") : null,
        usageExample:
          exampleVideos > 0
            ? t("pricing.usageExample.videos", { count: exampleVideos })
            : null,
        description: t(`pricing.${plan.id}.description`),
        limits: { monthly: planText.formatRuntime(plan.minuteLimit * 60), perVideo: planText.formatRuntime(plan.youtubeMaxMinutes * 60) },
        features: [
          // Video a month and the per-video length are in the limits block above the list.
          ...planText.highlights(plan).filter((line) => line !== genericScheduling && line !== planText.perVideo(plan) && line !== planText.monthly(plan)),
          // Creator schedules; plans without scheduling can still post right away.
          ...(scheduling ? [t("pricing.schedulingPlatforms")] : showScheduling ? [t("pricing.publishPlatforms")] : []),
          t("pricing.hosted.tracking"),
          t("pricing.hosted.exports"),
        ],
        cta: t(`pricing.${plan.id}.cta`),
        highlighted: plan.highlighted,
      };
    }),
  ];
}

type PlanLimits = { monthly: string; perVideo: string };

/** Video a month and the longest single video: the two limits people run into, before the feature list. */
function PlanLimitsBlock({ limits, note, className }: { limits: PlanLimits; note?: string | null; className?: string }) {
  const t = useTranslations("marketing");
  return (
    <dl className={cn("mt-6 divide-y border-y text-sm", className)} data-testid="plan-limits">
      {([["monthly", limits.monthly], ["perVideo", limits.perVideo]] as const).map(([key, value]) => (
        <div key={key} className="flex items-center justify-between gap-3 py-2.5">
          <dt className="flex items-center text-muted-foreground">
            {t(`pricing.limits.${key}`)}
            {key === "monthly" && note && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label={note}
                    className="ml-1 inline-flex rounded-full p-0.5 text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <InfoIcon className="size-3.5" />
                  </button>
                </TooltipTrigger>
                <TooltipContent
                  side="top"
                  sideOffset={6}
                  // Light so it stands out on the dark Pro card too.
                  className="max-w-60 bg-background text-foreground shadow-lg ring-1 ring-border [&_svg]:bg-background [&_svg]:fill-background"
                >
                  {note}
                </TooltipContent>
              </Tooltip>
            )}
          </dt>
          <dd className="shrink-0 font-semibold tracking-tight tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Feature({ children }: { children: React.ReactNode }) {
  return (
    <li className="flex items-start gap-3 text-sm">
      <CheckIcon className="mt-0.5 size-4 shrink-0 opacity-60" />
      <span>{children}</span>
    </li>
  );
}

/** `texts` is where the heading comes from, inside `marketing`. */
export function PricingSection({ authEnabled, texts = "combined.pricing" }: { authEnabled: boolean; texts?: "combined.pricing" | "footage.pricing" }) {
  const t = useTranslations("marketing");
  const tCommon = useTranslations("common");
  const planText = useBillingPlanText();
  const [billingInterval, setBillingInterval] = useState<BillingInterval>("month");
  const teamConfig = getTeamBillingConfig();
  const [teamSeats, setTeamSeats] = useState<number>(teamConfig.includedSeats);
  const teamPricing = calculateTeamPricing(teamSeats, billingInterval, teamConfig);
  const sale = useActiveSale();
  // While a sale covers yearly plans, pricing opens on yearly (the bigger saving), unless the visitor has chosen.
  const intervalChosen = useRef(false);
  useEffect(() => {
    if (sale && !intervalChosen.current && saleApplies(sale, "year")) setBillingInterval("year");
  }, [sale]);
  const chooseInterval = (value: BillingInterval) => {
    intervalChosen.current = true;
    setBillingInterval(value);
  };
  const plans = getPlans(t, tCommon, billingInterval, planText, sale);
  // Closed at first: price and limits decide most visits, the rest is one tap away.
  const [showAll, setShowAll] = useState(false);

  const hostedCta = (href: string, label: string, variant: "default" | "outline") => (
    <Button asChild size="lg" variant={variant} className={cn("h-12 w-full rounded-full text-sm", variant === "default" && CTA)}>
      {authEnabled ? (
        <Link href={href}>{label}<ArrowRightIcon className="size-4" /></Link>
      ) : (
        <a href={HOSTED_APP_URL} target="_blank" rel="noopener noreferrer">{t("combined.hero.ctaHosted")}<ExternalIcon className="size-4" /></a>
      )}
    </Button>
  );

  return (
    <section id="pricing" className={cn(SECTION, "scroll-mt-8 border-y bg-canvas")}>
      <div className="mx-auto max-w-6xl">
        <Heading title={t(`${texts}.title`, { price: planPrice(getPublicBillingPlans()[0], "month") })} body={t(`${texts}.body`)} />
        <div className="mt-10 flex justify-center">
          <BillingIntervalToggle className="rounded-full p-1 [&>button]:rounded-full [&>button]:px-4 [&>button]:py-2" value={billingInterval} onChange={chooseInterval} plan={getPublicBillingPlans()[0]} />
        </div>

        <div className="mx-auto mt-6 grid max-w-[30rem] gap-4 lg:max-w-none lg:grid-cols-3">
          {plans.map((plan) => (
            <div key={plan.id} className={cn("flex flex-col rounded-3xl bg-background p-6", plan.highlighted ? "ring-2 ring-brand" : "ring-1 ring-border")}>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-display text-xl font-bold tracking-tight">{plan.name}</h3>
                {plan.saleBadge && <span data-testid="sale-badge" className="rounded-md bg-brand-soft px-2 py-0.5 text-xs font-semibold text-brand">{plan.saleBadge}</span>}
                {plan.highlighted && <span className="rounded-full bg-foreground px-2.5 py-1 text-xs font-medium text-background">{t("pricing.popular")}</span>}
              </div>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground lg:min-h-[4.5rem]">{plan.description}</p>
              <div className="mt-5 @container">
                {/* A sale price is wide: the regular price goes on its own line so the period never wraps. */}
                {plan.onSale && plan.originalPrice && <p className="mb-1 text-base text-muted-foreground line-through">{plan.originalPrice}</p>}
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  {plan.originalPrice && !plan.onSale && <span className="text-lg text-muted-foreground line-through">{plan.originalPrice}</span>}
                  <span className="max-w-full whitespace-nowrap text-[clamp(1.9rem,16cqi,2.75rem)] font-semibold leading-none tracking-[-0.045em]">{plan.price}</span>
                  <span className="shrink-0 whitespace-nowrap text-sm text-muted-foreground">{plan.period}</span>
                </div>
                <p className="mt-1 min-h-4 text-xs text-muted-foreground">{plan.note}</p>
              </div>
              <div className="mt-6">
                {hostedCta("/sign-up", plan.cta, plan.highlighted ? "default" : "outline")}
              </div>
              <PlanLimitsBlock limits={plan.limits} note={plan.usageExample} />
              <ul hidden={!showAll} className="mt-6 space-y-3">
                {plan.features.map((feature) => <Feature key={feature}>{feature}</Feature>)}
                {plan.soon && (
                  <li className="flex items-start gap-3 text-sm text-muted-foreground">
                    <ClockIcon className="mt-0.5 size-4 shrink-0" />
                    <span>{plan.soon} <ComingSoonTag /></span>
                  </li>
                )}
              </ul>
            </div>
          ))}

          <div className="flex flex-col rounded-3xl bg-background p-6 ring-1 ring-border">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-display text-xl font-bold tracking-tight">{tCommon("plans.team")}</h3>
            </div>
            <p className="mt-2 text-sm leading-relaxed text-muted-foreground lg:min-h-[4.5rem]">{t("pricing.team.description")}</p>
            <div className="mt-5 @container">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                {billingInterval === "year" && teamPricing.monthsFree > 0 && <span className="text-lg text-muted-foreground line-through">${formatCurrencyAmount(teamPricing.annualFullPrice)}</span>}
                <span className="max-w-full whitespace-nowrap text-[clamp(1.9rem,16cqi,2.75rem)] font-semibold leading-none tracking-[-0.045em]">${formatCurrencyAmount(teamPricing.totalPrice)}</span>
                <span className="shrink-0 whitespace-nowrap text-sm text-muted-foreground">{billingInterval === "year" ? t("pricing.period.year") : t("pricing.period.month")}</span>
              </div>
              <p className="mt-1 min-h-4 text-xs text-muted-foreground">
                {billingInterval === "year"
                  ? t("pricing.billedYearly", { price: formatCurrencyAmount(Math.round(teamPricing.monthlyEquivalent * 100) / 100) })
                  : t("pricing.team.seatAddon", { seats: teamConfig.includedSeats, price: teamConfig.seatPriceMonthly, hours: Math.round(teamConfig.extraSeatMinuteLimit / 60) })}
              </p>
            </div>
            <div className="mt-6">{hostedCta("/sign-up?next=/settings/team", t("pricing.team.cta"), "outline")}</div>
            <div className="mt-6 flex items-center justify-between text-sm">
              <span className="font-medium">{t("pricing.team.seatsLabel", { count: teamPricing.seats })}</span>
              <div className="flex items-center gap-2">
                <button type="button" aria-label={t("pricing.team.decreaseSeats")} disabled={teamPricing.seats <= teamConfig.includedSeats} onClick={() => setTeamSeats((value) => Math.max(teamConfig.includedSeats, value - 1))} className="flex size-9 items-center justify-center rounded-md border transition-colors hover:bg-muted disabled:opacity-40"><MinusIcon className="size-4" /></button>
                <span className="w-6 text-center font-semibold tabular-nums">{teamPricing.seats}</span>
                <button type="button" aria-label={t("pricing.team.increaseSeats")} disabled={teamPricing.seats >= MAX_TEAM_SEATS} onClick={() => setTeamSeats((value) => Math.min(MAX_TEAM_SEATS, value + 1))} className="flex size-9 items-center justify-center rounded-md border transition-colors hover:bg-muted disabled:opacity-40"><PlusIcon className="size-4" /></button>
              </div>
            </div>
            <PlanLimitsBlock className="mt-4" limits={{ monthly: planText.formatRuntime(teamPricing.totalHours * 3600), perVideo: planText.formatRuntime(teamConfig.youtubeMaxMinutes * 60) }} />
            <ul hidden={!showAll} className="mt-6 space-y-3">
              <Feature>{t("pricing.team.features.pooledHours", { hours: teamPricing.totalHours })}</Feature>
              <Feature>{t("pricing.team.features.seats", { seats: teamPricing.seats })}</Feature>
              <Feature>{t("pricing.team.features.quality", { resolution: teamConfig.resolution, hours: Math.round(teamConfig.youtubeMaxMinutes / 60) })}</Feature>
              {/* Scheduling is only promised where publishing is offered, as on the Creator plan. */}
              <Feature>{t(socialPublishingStage() === "off" ? "pricing.team.features.aiEdits" : "pricing.team.features.sharedWorkspace", { aiEdits: teamConfig.aiEditLimit })}</Feature>
              <Feature>{t("pricing.team.features.roles")}</Feature>
            </ul>
          </div>
        </div>
        <div className="mt-6 text-center">
          <button type="button" aria-expanded={showAll} onClick={() => setShowAll((open) => !open)} className="rounded-full px-4 py-2 text-sm font-medium underline underline-offset-4">{t(showAll ? "combined.pricing.showLess" : "combined.pricing.showAll")}</button>
        </div>
        <div className="mx-auto mt-6 flex max-w-[30rem] flex-col gap-4 px-6 pt-4 lg:max-w-none lg:flex-row lg:items-center lg:justify-between lg:gap-10">
          <div>
            <h3 className="text-lg font-semibold tracking-tight">{tCommon("plans.selfHost")} <span className="ml-1 font-normal text-muted-foreground">$0 {t("pricing.period.forever")}</span></h3>
            <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
              {t("combined.pricing.selfHost")}{" "}
              <Link href={SELF_HOSTING_GUIDE_HREF} className="underline underline-offset-2 hover:text-foreground">{t("pricing.selfHostGuide")}</Link>
            </p>
          </div>
          <Button asChild variant="outline" size="lg" className="h-12 shrink-0 rounded-full px-6 text-sm">
            <a href={GITHUB_URL} target="_blank" rel="noopener noreferrer"><GithubIcon className="size-4" />{t("pricing.selfHost.cta")}</a>
          </Button>
        </div>
        <p className="mx-auto mt-8 max-w-[60ch] text-center text-sm leading-relaxed text-muted-foreground">{t("pricing.clipsNote")}</p>
      </div>
    </section>
  );
}
