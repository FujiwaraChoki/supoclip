"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { ArrowRightIcon, CheckIcon, ClockIcon, CloseIcon, LoadingIcon, ServerIcon } from "@/components/icons";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { CreatorCodeField } from "@/components/billing/creator-code-field";
import { UpgradeExamplesGallery } from "@/components/billing/upgrade-examples-gallery";
import { AgentFilm } from "@/components/agent/onboarding/agent-film";
import { CountUp, FontIllustration, LengthIllustration } from "@/components/billing/upgrade-illustrations";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import type { BillingSummary } from "@/hooks/use-billing-summary";
import { usePageRestored } from "@/hooks/use-page-restored";
import { useTeamRole } from "@/hooks/use-workspace";
import {
  annualFullPrice,
  annualMonthlyEquivalent,
  annualMonthsFree,
  billingPlanMessageKey,
  getNextBillingPlan,
  getPublicBillingPlans,
  planPrice,
  liveClippingAdvertised, socialPublishingStage,
  type BillingInterval,
  type BillingPlanId,
  type PublicBillingPlan,
} from "@/lib/billing-plans";
import { trackEvent } from "@/lib/analytics";
import { track } from "@/lib/datafast";
import { PaymentFailedBanner } from "@/components/payment-failed-banner";
import { startUpgrade } from "@/lib/start-upgrade";
import { hasPaidAccess, stripePaymentNeedsUpdate } from "@/lib/subscription-status";
import { cn } from "@/lib/utils";

export type UpgradeReason =
  | { kind: "start" }
  | { kind: "limit"; requiredMinutes?: number; remainingMinutes?: number }
  // A team admin's limit for this member (0 = paused). A plan change does not lift it.
  | { kind: "member_limit"; limit: number; remaining: number; requiredMinutes?: number }
  | { kind: "video_too_long"; durationSeconds: number; maxSeconds: number }
  | { kind: "custom_fonts" }
  /** Agent is a Creator feature; `trialUsed` when a Pro account has used its free messages. */
  | { kind: "agent"; trialUsed?: boolean }
  /** Clipping a stream while it is live is a Creator feature. */
  | { kind: "live" }
  /** A free preview: `more` clips are waiting to be unlocked. */
  | { kind: "preview"; more: number }
  | { kind: "explore" };

type UpgradeBilling = Pick<
  BillingSummary,
  | "plan"
  | "subscription_status"
  | "subscription_provider"
  | "usage_count"
  | "minute_limit"
  | "remaining_minutes"
  | "period_end"
  | "upgrade_required"
  | "workspace_type"
  | "team_id"
  | "team_name"
  | "seat_limit"
  | "member_minute_limit"
  | "member_remaining_minutes"
  | "member_limit_reached"
>;

type MemberLimitBilling = Pick<BillingSummary, "member_minute_limit" | "member_remaining_minutes" | "member_limit_reached">;

/**
 * The prompt for a member stopped by their own team limit, or null when that limit is not
 * what stands in the way. `requiredMinutes` is set when one video is longer than what is left.
 */
export function memberLimitReason(
  billing: MemberLimitBilling | null | undefined,
  requiredMinutes?: number,
): Extract<UpgradeReason, { kind: "member_limit" }> | null {
  const limit = billing?.member_minute_limit;
  if (typeof limit !== "number") return null;
  if (!billing?.member_limit_reached && limit !== 0) return null;
  const remaining = Math.max(0, billing?.member_remaining_minutes ?? 0);
  return { kind: "member_limit", limit, remaining, ...(requiredMinutes !== undefined ? { requiredMinutes } : {}) };
}

/**
 * Maps a backend error to the upgrade prompt that resolves it, or null when an
 * upgrade wouldn't help (e.g. a video longer than even the next plan allows).
 */
export function upgradeReasonForError(
  code: string | null | undefined,
  detail: Record<string, unknown> | null | undefined,
  nextPlanYoutubeMaxMinutes: number | undefined,
): UpgradeReason | null {
  if (code === "SUBSCRIPTION_REQUIRED") {
    const billing = detail?.billing as
      | {
          plan?: string;
          subscription_status?: string;
          subscription_provider?: string | null;
          required_minutes?: number;
          remaining_minutes?: number | null;
          member_minute_limit?: number | null;
          member_remaining_minutes?: number | null;
          member_limit_reached?: boolean;
        }
      | undefined;
    const isPaid = hasPaidAccess(billing?.plan, billing?.subscription_status, billing?.subscription_provider);
    if (!isPaid) return { kind: "start" };
    // The member's own limit, not the plan's: say so instead of pairing the video with the team pool.
    const memberLimit = memberLimitReason(
      billing,
      typeof billing?.required_minutes === "number" ? billing.required_minutes : undefined,
    );
    if (memberLimit) return memberLimit;
    // The video is longer than the minutes left this month.
    if (typeof billing?.required_minutes === "number" && typeof billing.remaining_minutes === "number") {
      return { kind: "limit", requiredMinutes: billing.required_minutes, remainingMinutes: billing.remaining_minutes };
    }
    return { kind: "limit" };
  }
  if (code === "VIDEO_TOO_LONG" && nextPlanYoutubeMaxMinutes) {
    const durationSeconds = Number(detail?.duration_seconds);
    const maxSeconds = Number(detail?.max_duration_seconds);
    if (Number.isFinite(durationSeconds) && Number.isFinite(maxSeconds) && durationSeconds <= nextPlanYoutubeMaxMinutes * 60) {
      return { kind: "video_too_long", durationSeconds, maxSeconds };
    }
  }
  return null;
}

/** Everything the prompts need to decide what (if anything) to offer. */
export function getUpgradeState(billing: UpgradeBilling | null | undefined) {
  if (!billing) return null;
  const isPaid = hasPaidAccess(billing.plan, billing.subscription_status, billing.subscription_provider);
  // A failed Stripe invoice still owns the customer. Don't sell them another subscription.
  const needsPayment = stripePaymentNeedsUpdate(billing);
  const nextPlan = needsPayment ? null : getNextBillingPlan(isPaid ? billing.plan : "free");
  // App Store subscriptions can only change plans inside the iOS app.
  const managedByAppStore = isPaid && billing.subscription_provider === "apple";
  // Allowances are minutes of source video per month.
  const limit = billing.minute_limit ?? null;
  const remaining = billing.remaining_minutes ?? null;
  const atLimit = isPaid && billing.upgrade_required;
  const nearLimit =
    isPaid && !atLimit && limit !== null && limit > 0 && remaining !== null && remaining <= Math.ceil(limit * 0.2);

  return {
    isPaid,
    nextPlan: managedByAppStore ? null : nextPlan,
    managedByAppStore,
    atLimit,
    nearLimit,
    remaining,
    limit,
    needsPayment,
    resetsOn: billing.period_end ? formatDate(billing.period_end) : null,
  };
}

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, { month: "long", day: "numeric" });
}

export function useBillingPlanText() {
  const t = useTranslations("billing");
  const common = useTranslations("common");
  const formatMinutes = (minutes: number) =>
    minutes >= 60 && minutes % 60 === 0
      ? common("duration.hours", { count: minutes / 60 })
      : common("duration.minutes", { count: minutes });
  const formatRuntime = (seconds: number) => {
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return t("runtime.minutes", { count: minutes });
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? t("runtime.hoursMinutes", { hours, minutes: rest }) : t("runtime.hours", { count: hours });
  };
  const planName = (plan: string | null | undefined) => common(`plans.${billingPlanMessageKey(plan)}`);
  const monthly = (plan: PublicBillingPlan) => t("highlights.minutes", { length: formatMinutes(plan.minuteLimit) });
  const perVideo = (plan: PublicBillingPlan) => t("highlights.youtube", { length: formatMinutes(plan.youtubeMaxMinutes) });
  // The two limits people run into come first: video a month, then the longest single video.
  const highlights = (plan: PublicBillingPlan) => [
    monthly(plan),
    perVideo(plan),
    plan.resolution === "1080p" ? t("highlights.fullHd") : t("highlights.hd"),
    ...(plan.scheduling && socialPublishingStage() === "live" ? [t("highlights.scheduling")] : []),
    ...(plan.id === "scale" && liveClippingAdvertised() ? [t("highlights.live")] : []),
    plan.id === "pro" ? t("highlights.fonts") : t("highlights.priority"),
  ];
  // Shown apart from the highlights with a "Coming soon" tag until publishing launches.
  const comingSoon = (plan: PublicBillingPlan) =>
    plan.scheduling && socialPublishingStage() === "soon" ? t("highlights.scheduling") : null;
  return { t, common, formatMinutes, formatRuntime, planName, monthly, perVideo, highlights, comingSoon };
}

function copyFor(
  reason: UpgradeReason,
  billing: UpgradeBilling | null | undefined,
  target: PublicBillingPlan | undefined,
  text: ReturnType<typeof useBillingPlanText>,
) {
  const planName = text.planName(billing?.plan);
  const targetName = target ? text.planName(target.id) : undefined;
  const state = getUpgradeState(billing);
  const t = text.t;
  const isTeam = billing?.workspace_type === "team" || billing?.plan === "team";
  const team = billing?.team_name || text.planName("team");
  switch (reason.kind) {
    case "member_limit":
      return {
        eyebrow: t("upgrade.member.eyebrow", { team }),
        title:
          reason.limit === 0
            ? t("upgrade.member.pausedTitle")
            : reason.requiredMinutes !== undefined && reason.remaining > 0
              ? t("upgrade.member.titleShort", { required: reason.requiredMinutes, remaining: reason.remaining })
              : t("upgrade.member.title", { limit: reason.limit }),
        body:
          reason.limit === 0
            ? t("upgrade.member.pausedBody")
            : t(state?.resetsOn ? "upgrade.member.bodyRefresh" : "upgrade.member.bodyPeriod", {
                limit: reason.limit,
                date: state?.resetsOn ?? "",
              }),
      };
    case "start":
      if (isTeam) {
        return {
          eyebrow: t("upgrade.start.eyebrow"),
          title: t("upgrade.teamStart.title", { team }),
          body: t("upgrade.teamStart.body"),
        };
      }
      return {
        eyebrow: t("upgrade.start.eyebrow"),
        title: t("upgrade.start.title"),
        body: t("upgrade.start.body"),
      };
    case "limit":
      return {
        eyebrow: t("upgrade.limit.eyebrow"),
        title:
          reason.requiredMinutes !== undefined && reason.remainingMinutes !== undefined
            ? t("upgrade.limit.titleShort", { required: reason.requiredMinutes, remaining: reason.remainingMinutes })
            : state?.limit
              ? t("upgrade.limit.titleMinutes", { length: text.formatMinutes(state.limit), plan: planName })
              : t("upgrade.limit.titleAll", { plan: planName }),
        body: targetName
          ? t(state?.resetsOn ? "upgrade.limit.bodyRefreshKeep" : "upgrade.limit.bodyPeriodKeep", {
              date: state?.resetsOn ?? "",
              plan: targetName,
              length: text.formatMinutes(target?.minuteLimit ?? 0),
            })
          : t(state?.resetsOn ? "upgrade.limit.bodyRefresh" : "upgrade.limit.bodyPeriod", {
              date: state?.resetsOn ?? "",
            }),
      };
    case "video_too_long":
      return {
        eyebrow: t("upgrade.long.eyebrow"),
        title: t("upgrade.long.title", {
          plan: targetName ?? t("upgrade.long.fallbackPlan"),
          runtime: text.formatRuntime(reason.durationSeconds),
        }),
        body: target
          ? t("upgrade.long.body", {
              plan: planName,
              length: text.formatMinutes(Math.round(reason.maxSeconds / 60)),
              next: targetName ?? "",
              nextLength: text.formatMinutes(target.youtubeMaxMinutes),
            })
          : t("upgrade.long.bodyNoNext", {
              plan: planName,
              length: text.formatMinutes(Math.round(reason.maxSeconds / 60)),
            }),
      };
    case "custom_fonts":
      return {
        eyebrow: t("upgrade.fonts.eyebrow"),
        title: t("upgrade.fonts.title"),
        body: t("upgrade.fonts.body"),
      };
    case "preview":
      return {
        eyebrow: t("upgrade.preview.eyebrow"),
        title: t("upgrade.preview.title", { count: reason.more }),
        body: t("upgrade.preview.body"),
      };
    case "live":
      return {
        eyebrow: t("upgrade.live.eyebrow"),
        title: t("upgrade.live.title"),
        body: t("upgrade.live.body"),
      };
    case "agent":
      return {
        eyebrow: t("upgrade.agent.eyebrow"),
        title: t(reason.trialUsed ? "upgrade.agent.titleUsed" : "upgrade.agent.title"),
        body: t(reason.trialUsed ? "upgrade.agent.bodyUsed" : "upgrade.agent.body"),
      };
    default:
      return {
        eyebrow: t("upgrade.explore.eyebrow"),
        title: targetName ? t("upgrade.explore.title", { plan: targetName }) : t("upgrade.explore.titleFallback"),
        body: t("upgrade.explore.body"),
      };
  }
}

interface UpgradeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  reason: UpgradeReason;
  billing: UpgradeBilling | null | undefined;
  /** Where the prompt was shown, for analytics. */
  source: string;
  /** A page on this site checkout returns to (a free preview project); Settings otherwise. */
  returnTo?: string;
  /** Runs right before checkout opens (e.g. to keep the pasted link for the way back); undone by `onCheckoutFailed`. */
  onCheckoutStart?: (plan: BillingPlanId) => void;
  onCheckoutFailed?: () => void;
}

export function UpgradeDialog({ open, onOpenChange, reason, billing, source, returnTo, onCheckoutStart, onCheckoutFailed }: UpgradeDialogProps) {
  const text = useBillingPlanText();
  const settings = useTranslations("settings");
  const state = getUpgradeState(billing);
  const isTeamWorkspace = billing?.workspace_type === "team" || billing?.plan === "team";
  const teamRole = useTeamRole(isTeamWorkspace ? billing?.team_id : null);
  // Only the owner can start the plan, add seats or fix a payment. Until the role is known, keep the link.
  const canManageTeamBilling = teamRole === null || teamRole === "owner";
  // An admin set this member's limit: nothing here can be bought, so there is nothing to offer.
  const memberLimited = reason.kind === "member_limit";
  const subscribed = state?.isPaid && billing?.subscription_provider !== "grant";
  const compact = Boolean(state?.needsPayment) || memberLimited;
  const allPlans = getPublicBillingPlans();
  // Free users choose between every plan; subscribers see their plan next to the step up.
  const options: PublicBillingPlan[] = isTeamWorkspace
    ? []
    : subscribed
      ? (state.nextPlan ? [state.nextPlan] : [])
      : allPlans;
  const currentPlan = subscribed ? allPlans.find((plan) => plan.id === billing?.plan) : undefined;
  const preferred = preferredPlan(reason, options);
  const [selected, setSelected] = useState<BillingPlanId | undefined>(preferred);
  const [billingInterval, setBillingInterval] = useState<BillingInterval>("month");
  const [isRedirecting, setIsRedirecting] = useState(false);
  usePageRestored(() => setIsRedirecting(false));

  useEffect(() => {
    if (open) {
      setSelected(preferred);
      track("upgrade_prompt_viewed", { reason: reason.kind, source, plan: billing?.plan ?? "free" });
      trackEvent("upgrade_dialog_shown", { reason: reason.kind, plan: billing?.plan ?? "free", source });
    }
    // Only re-run when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const target = options.find((plan) => plan.id === selected) ?? options[0];
  const copy = copyFor(reason, billing, target, text);

  const handleContinue = async () => {
    if (!target) return;
    setIsRedirecting(true);
    try {
      onCheckoutStart?.(target.id);
      await startUpgrade(target.id, `${source}:${reason.kind}`, billingInterval, returnTo);
    } catch (error) {
      onCheckoutFailed?.();
      toast.error(error instanceof Error ? error.message : text.t("checkoutError"));
      setIsRedirecting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className={cn("max-h-[calc(100dvh-2rem)] gap-0 overflow-x-hidden overflow-y-auto p-0", compact ? "max-w-lg" : "max-w-3xl sm:grid-cols-[1.1fr_1fr]")}>
        <DialogClose className="absolute right-4 top-4 z-10 rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground">
          <CloseIcon className="size-4" />
          <span className="sr-only">{text.common("close")}</span>
        </DialogClose>
        <div className="flex flex-col p-6 sm:p-8">
          {state?.needsPayment && !memberLimited ? (
            <>
              <DialogTitle className="sr-only">{settings("paymentFailed.message")}</DialogTitle>
              <DialogDescription className="sr-only">{settings("paymentFailed.paused")}</DialogDescription>
            </>
          ) : (
            <>
              <p className="text-xs font-medium text-muted-foreground">{copy.eyebrow}</p>
              <DialogTitle className="mt-2 font-display text-2xl font-bold leading-tight tracking-tight">{copy.title}</DialogTitle>
              <DialogDescription className="mt-2 text-sm leading-relaxed text-muted-foreground">{copy.body}</DialogDescription>
            </>
          )}

          {memberLimited ? null : state?.needsPayment ? (
            <PaymentFailedBanner className="mt-6" teamId={isTeamWorkspace ? billing?.team_id : undefined} />
          ) : isTeamWorkspace ? (
            <div className="mt-6 rounded-xl border app:border-transparent bg-muted/40 app:bg-card app:shadow-surface p-4 text-sm text-muted-foreground">
              <p>
                {canManageTeamBilling
                  ? text.t("teamWorkspaceBody", { team: billing?.team_name || text.planName("team") })
                  : text.t("teamAskOwner", { team: billing?.team_name || text.planName("team") })}
              </p>
            </div>
          ) : state?.managedByAppStore ? (
            <p className="mt-6 rounded-xl border app:border-transparent bg-muted/40 app:bg-card app:shadow-surface px-4 py-3 text-sm text-muted-foreground">
              {text.t("appStore")}
            </p>
          ) : (
            <>
              {options.length > 0 && (
                <BillingIntervalToggle className="mt-6 self-start" value={billingInterval} onChange={setBillingInterval} plan={options[0]} />
              )}
              <div className="mt-3 space-y-2" role="radiogroup" aria-label={text.t("plansLabel")}>
                {currentPlan && <PlanOption plan={currentPlan} interval={billingInterval} current />}
                {options.map((plan) => (
                  <PlanOption
                    key={plan.id}
                    plan={plan}
                    interval={billingInterval}
                    selected={plan.id === target?.id}
                    recommended={options.length > 1 && plan.id === preferred}
                    onSelect={() => setSelected(plan.id)}
                  />
                ))}
              </div>
            </>
          )}

          {!subscribed && !state?.needsPayment && !isTeamWorkspace && (
            <div className="mt-3 rounded-lg border app:border-transparent bg-muted/30 app:bg-card app:shadow-surface px-4 py-3">
              <div className="flex items-center gap-3">
                <ServerIcon className="size-4 shrink-0 text-muted-foreground" />
                <p className="flex-1 text-sm font-semibold">{text.t("selfHosted.title")}</p>
                <span className="text-sm font-semibold">{text.common("plans.free")}</span>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{text.t("selfHosted.body")}</p>
              <Link
                href="/blog/self-host-supoclip-docker"
                className="mt-3 inline-flex items-center gap-1 text-sm font-medium underline underline-offset-4 hover:text-muted-foreground"
              >
                {text.t("selfHosted.guide")} <ArrowRightIcon className="size-3.5" />
              </Link>
            </div>
          )}

          {target && !subscribed && !state?.needsPayment && <CreatorCodeField className="mt-4 self-start" />}

          <div className="mt-6 flex flex-col gap-2">
            {isTeamWorkspace && !state?.needsPayment && !memberLimited && canManageTeamBilling && (
              <Button asChild size="lg" onClick={() => onOpenChange(false)}>
                <Link href="/settings/team">
                  {text.t("manageTeamSeats")}
                  <ArrowRightIcon className="size-4" />
                </Link>
              </Button>
            )}
            {target && !isTeamWorkspace && !state?.managedByAppStore && !state?.needsPayment && (
              <Button size="lg" onClick={handleContinue} disabled={isRedirecting}>
                {isRedirecting ? <LoadingIcon className="size-4 animate-spin" /> : null}
                {isRedirecting ? text.t("openingCheckout") : text.t("continueWith", { name: text.planName(target.id) })}
                {!isRedirecting && <ArrowRightIcon className="size-4" />}
              </Button>
            )}
            <Button variant="ghost" onClick={() => onOpenChange(false)} className="text-muted-foreground">
              {memberLimited || (isTeamWorkspace && !canManageTeamBilling) ? text.common("close") : text.t("maybeLater")}
            </Button>
          </div>
          {target && !state?.managedByAppStore && !state?.needsPayment && (
            <p className="mt-3 text-center text-[11px] text-muted-foreground">
              {subscribed ? text.t("prorated") : text.t("cancelAnytime")}
            </p>
          )}
        </div>

        {!compact && <PlanShowcase reason={reason} plan={target ?? currentPlan} currentPlan={currentPlan} />}
      </DialogContent>
    </Dialog>
  );
}

function preferredPlan(reason: UpgradeReason, options: PublicBillingPlan[]): BillingPlanId | undefined {
  if (reason.kind === "video_too_long") {
    const fits = options.find((plan) => plan.youtubeMaxMinutes * 60 >= reason.durationSeconds);
    if (fits) return fits.id;
  }
  if (reason.kind === "agent" || reason.kind === "live") {
    const creator = options.find((plan) => plan.id === "scale");
    if (creator) return creator.id;
  }
  return (options.find((plan) => plan.highlighted) ?? options[0])?.id;
}

/** Monthly / yearly switch; the yearly label shows what it saves. */
export function BillingIntervalToggle({
  value,
  onChange,
  plan,
  className,
}: {
  value: BillingInterval;
  onChange: (interval: BillingInterval) => void;
  /** Used to state the yearly saving. */
  plan?: PublicBillingPlan;
  className?: string;
}) {
  const text = useBillingPlanText();
  const monthsFree = plan ? annualMonthsFree(plan) : 0;
  return (
    <div role="radiogroup" aria-label={text.t("interval.label")} className={cn("inline-flex rounded-lg border app:border-transparent app:bg-muted app:shadow-[inset_0_0_0_1px_var(--border)] p-0.5 text-sm", className)}>
      {(["month", "year"] as const).map((option) => (
        <button
          key={option}
          type="button"
          role="radio"
          aria-checked={value === option}
          onClick={() => onChange(option)}
          className={cn(
            "rounded-md px-3 py-1 font-medium transition-colors",
            value === option ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option === "month" ? text.t("interval.monthly") : text.t("interval.yearly")}
          {option === "year" && monthsFree > 0 && (
            <span className={cn("ml-1.5 text-xs font-normal", value === option ? "text-background/70" : "text-muted-foreground")}>
              {text.t("interval.monthsFree", { count: monthsFree })}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

function PlanOption({
  plan,
  interval,
  current,
  selected,
  recommended,
  onSelect,
}: {
  plan: PublicBillingPlan;
  interval: BillingInterval;
  current?: boolean;
  selected?: boolean;
  recommended?: boolean;
  onSelect?: () => void;
}) {
  const text = useBillingPlanText();
  return (
    <button
      type="button"
      role="radio"
      aria-checked={Boolean(selected)}
      disabled={current}
      onClick={onSelect}
      className={cn(
        "flex w-full items-center gap-3 rounded-lg border app:border-transparent px-4 py-3 text-left transition-colors",
        current && "cursor-default bg-muted/40 text-muted-foreground",
        !current && "hover:border-foreground/30 app:hover:bg-muted",
        selected && "border-foreground ring-1 ring-foreground app:bg-accent app:ring-0 app:hover:bg-accent",
      )}
    >
      <span
        className={cn(
          "flex size-4 shrink-0 items-center justify-center rounded-full border",
          selected ? "border-foreground bg-foreground text-background" : "border-muted-foreground/40",
          current && "invisible",
        )}
      >
        {selected && <CheckIcon className="size-2.5" />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-sm font-semibold">
          {text.planName(plan.id)}
          {current && <span className="text-xs font-normal text-muted-foreground">{text.t("currentPlan")}</span>}
          {recommended && <span className="text-xs font-normal text-muted-foreground">{text.t("mostPopular")}</span>}
        </span>
        <span className="block text-xs text-muted-foreground">
          {text.t("minutesEach", {
            minutes: text.formatMinutes(plan.minuteLimit),
            resolution: plan.resolution,
            length: text.formatMinutes(plan.youtubeMaxMinutes),
          })}
        </span>
      </span>
      <span className="text-right text-sm font-semibold tabular-nums">
        {interval === "year" && annualMonthsFree(plan) > 0 && (
          <span className="mr-1.5 text-xs font-normal text-muted-foreground line-through">${annualFullPrice(plan)}</span>
        )}
        ${planPrice(plan, interval)}
        <span className="text-xs font-normal text-muted-foreground">{interval === "year" ? text.t("perYear") : text.t("perMonth")}</span>
        {interval === "year" && (
          <span className="block text-[11px] font-normal text-muted-foreground">
            {text.t("monthlyEquivalent", { price: annualMonthlyEquivalent(plan) })}
          </span>
        )}
      </span>
    </button>
  );
}

/** The right-hand panel: a reason-specific illustration or a live moving collage of real clips. */
function PlanShowcase({
  reason,
  plan,
  currentPlan,
}: {
  reason: UpgradeReason;
  plan: PublicBillingPlan | undefined;
  currentPlan: PublicBillingPlan | undefined;
}) {
  const text = useBillingPlanText();
  const isSpecificIllustration = reason.kind === "video_too_long" || reason.kind === "custom_fonts";

  if (reason.kind === "agent") {
    return (
      <div className="hidden flex-col justify-center border-l app:border-l-0 bg-muted/50 p-6 sm:flex">
        <div className="overflow-hidden rounded-2xl border app:border-0 bg-canvas shadow-[0_24px_60px_-36px_rgb(28_25_23/0.5)]">
          <AgentFilm active />
        </div>
        <ul className="mt-6 space-y-2 border-t app:border-t-0 pt-5">
          {[0, 1, 2].map((perk) => (
            <li key={perk} className="flex items-start gap-2 text-sm">
              <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
              {text.t(`upgrade.agent.perks.${perk}`)}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  if (reason.kind === "live") {
    return (
      <div className="hidden flex-col justify-center border-l app:border-l-0 bg-muted/50 p-6 sm:flex">
        <ul className="space-y-2">
          {[0, 1, 2].map((perk) => (
            <li key={perk} className="flex items-start gap-2 text-sm">
              <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
              {text.t(`upgrade.live.perks.${perk}`)}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  if (isSpecificIllustration) {
    return (
      <div className="hidden flex-col border-l app:border-l-0 bg-muted/50 p-8 sm:flex">
        <div className="flex flex-1 flex-col justify-center">
          {plan &&
            (reason.kind === "video_too_long" ? (
              <LengthIllustration
                durationSeconds={reason.durationSeconds}
                currentLimitSeconds={reason.maxSeconds}
                nextLimitSeconds={plan.youtubeMaxMinutes * 60}
                durationLabel={text.formatRuntime(reason.durationSeconds)}
                currentLabel={`${currentPlan ? text.planName(currentPlan.id) : text.t("illustration.today")} · ${text.formatMinutes(Math.round(reason.maxSeconds / 60))}`}
                nextLabel={`${text.planName(plan.id)} · ${text.formatMinutes(plan.youtubeMaxMinutes)}`}
              />
            ) : (
              <FontIllustration />
            ))}
        </div>

        {plan && (
          <ul className="mt-8 space-y-2 border-t app:border-t-0 pt-5">
            {text.highlights(plan).map((highlight) => (
              <li key={highlight} className="flex items-start gap-2 text-sm">
                <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                {highlight}
              </li>
            ))}
            {text.comingSoon(plan) && (
              <li className="flex items-start gap-2 text-sm text-muted-foreground">
                <ClockIcon className="mt-0.5 size-3.5 shrink-0" />
                <span>
                  {text.comingSoon(plan)} <ComingSoonTag />
                </span>
              </li>
            )}
          </ul>
        )}
      </div>
    );
  }

  const hoursLabel = plan
    ? currentPlan
      ? text.t("illustration.hoursUpFrom", { count: currentPlan.minuteLimit / 60 })
      : text.t("illustration.hoursWith", { plan: text.planName(plan.id) })
    : null;
  // Monthly hours are already the headline above, so keep the compact summary focused on the rest.
  const compactHighlights = plan ? text.highlights(plan).slice(1) : [];

  return (
    <div className="hidden flex-col overflow-hidden border-l app:border-l-0 bg-muted/50 sm:flex">
      {plan && (
        <div className="shrink-0 px-6 pb-3 pt-6">
          <div className="flex items-baseline gap-2.5 pr-8">
            <p className="font-display text-4xl font-bold leading-none tracking-tight tabular-nums">
              <CountUp key={plan.id} from={currentPlan ? currentPlan.minuteLimit / 60 : 0} to={plan.minuteLimit / 60} />
            </p>
            <p className="text-sm leading-snug text-muted-foreground">{hoursLabel}</p>
          </div>
          <ul className="mt-2.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {compactHighlights.map((highlight) => (
              <li key={highlight} className="inline-flex items-center gap-1">
                <CheckIcon className="size-3 shrink-0 text-foreground/70" />
                <span>{highlight}</span>
              </li>
            ))}
            {text.comingSoon(plan) && (
              <li className="inline-flex items-center gap-1">
                <ClockIcon className="size-3 shrink-0" />
                <span>
                  {text.comingSoon(plan)} <ComingSoonTag />
                </span>
              </li>
            )}
          </ul>
        </div>
      )}

      <UpgradeExamplesGallery className="min-h-[340px]" />
    </div>
  );
}

/** Small muted tag for features that are announced but not live yet. */
export function ComingSoonTag({ className }: { className?: string }) {
  const text = useBillingPlanText();
  return (
    <span className={cn("ml-1 inline-block rounded-full border px-1.5 py-px align-middle text-[10px] font-medium leading-4", className)}>
      {text.t("comingSoon")}
    </span>
  );
}

interface UpgradeNudgeProps {
  title: string;
  description?: string;
  action?: string;
  onAction?: () => void;
  loading?: boolean;
  className?: string;
}

/** A quiet inline row for places where a modal would be too much. */
export function UpgradeNudge({ title, description, action, onAction, loading, className }: UpgradeNudgeProps) {
  return (
    <div className={cn("flex items-center gap-4 rounded-lg border app:rounded-xl app:border-transparent app:bg-card app:shadow-surface px-4 py-3", className)}>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{title}</p>
        {description && <p className="text-xs text-muted-foreground">{description}</p>}
      </div>
      {action && onAction && (
        <Button type="button" size="sm" variant="outline" onClick={onAction} disabled={loading} className="shrink-0">
          {loading && <LoadingIcon className="size-3.5 animate-spin" />}
          {action}
        </Button>
      )}
    </div>
  );
}
