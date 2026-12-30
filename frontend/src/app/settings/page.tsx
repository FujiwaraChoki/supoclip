"use client";

import { useState, useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

import { PAGE_NARROW, PageHeader, PageSection, SECTION_TITLE } from "@/components/app/page";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { PaymentFailedBanner } from "@/components/payment-failed-banner";
import { SubscriptionCancelBanner } from "@/components/subscription-cancel-banner";
import { DeleteAccountSection } from "@/components/delete-account-section";
import { EmailChangeSection } from "@/components/email-change-section";
import { Skeleton } from "@/components/ui/skeleton";
import { Select, SelectContent, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { useSession } from "@/lib/auth-client";
import { useSocialAccess } from "@/hooks/use-social-access";
import { useWorkspace } from "@/hooks/use-workspace";
import {
  annualFullPrice,
  annualMonthlyEquivalent,
  annualMonthsFree,
  getPublicBillingPlans,
  getTeamBillingConfig,
  isPaidBillingPlan,
  planPrice,
  type BillingInterval,
  type BillingPlanId,
} from "@/lib/billing-plans";
import { LanguageSwitcher } from "@/components/language-switcher";
import { ChatSettings } from "@/components/agent/chat-settings";
import { BillingIntervalToggle, ComingSoonTag, UpgradeNudge, getUpgradeState, useBillingPlanText } from "@/components/billing/upgrade-prompt";
import { billingSummaryKey, useBillingSummary, type BillingSummary } from "@/hooks/use-billing-summary";
import { createOptionKeys, fetchFonts } from "@/lib/queries/create-options";
import {
  settingsKeys,
  useAwaitPaidPlan,
  usePreferences,
  type UserPreferences,
} from "@/lib/queries/settings-preferences";
import { startUpgrade } from "@/lib/start-upgrade";
import { desktopPlan } from "@/lib/desktop-plan";
import { signInPath } from "@/lib/auth-redirect";
import { CreatorCodeField } from "@/components/billing/creator-code-field";
import { CustomPlanCodeField } from "@/components/billing/custom-plan-code-field";
import { usePageRestored } from "@/hooks/use-page-restored";
import { CancelSubscriptionDialog } from "@/components/billing/cancel-subscription-dialog";
import { pickCancellationOffer } from "@/lib/cancellation-feedback";
import { UpgradeThankYou } from "@/components/billing/upgrade-thank-you";
import { toast } from "sonner";
import { track } from "@/lib/datafast";
import Link from "next/link";
import { AlertIcon, CheckIcon, ChevronRightIcon, ClockIcon, LoadingIcon, TeamIcon } from "@/components/icons";
import { cn } from "@/lib/utils";
import { DEFAULT_SITE_URL, GITHUB_URL } from "@/lib/site";
import { FontSelectOption, type FontOption } from "@/components/font-select-option";

const NO_FONTS: FontOption[] = [];

/** Paid and billed here: what the plan card thanks someone for after checkout. */
const isPaidSummary = (summary: BillingSummary) => summary.monetization_enabled && summary.subscription_provider !== "grant" && isPaidBillingPlan(summary.plan);

const isCustomSummary = (summary: BillingSummary) => isPaidSummary(summary) && summary.custom_plan === true;

/** The plan someone picked in the desktop app before they came here. */
const CHOSEN = "ring-2 ring-foreground/60 ring-offset-2 ring-offset-background";

function preferencesSnapshot(preferences: UserPreferences) {
  return JSON.stringify([
    preferences.fontFamily,
    preferences.fontSize,
    preferences.fontColor,
    preferences.notifyOnCompletion ?? true,
    preferences.notifyOnPublish ?? false,
  ]);
}

/** Make every font the server offers drawable by name in the font picker. */
function injectFontFaces(fonts: FontOption[]) {
  const fontFaceStyles = fonts.map((font) => {
    return `
      @font-face {
        font-family: '${font.name}';
        src: url('/api/fonts/${font.name}') format('truetype');
        font-weight: normal;
        font-style: normal;
      }
    `;
  }).join('\n');

  const styleElement = document.createElement('style');
  styleElement.id = 'custom-fonts';
  styleElement.innerHTML = fontFaceStyles;

  // Remove existing custom fonts style if present
  document.getElementById('custom-fonts')?.remove();
  document.head.appendChild(styleElement);
}

export default function SettingsPage() {
  const [fontFamily, setFontFamily] = useState("TikTokSans-Regular");
  const [fontSize, setFontSize] = useState(24);
  const [fontColor, setFontColor] = useState("#FFFFFF");
  const [completionEmails, setCompletionEmails] = useState(true);
  const [publishEmails, setPublishEmails] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const [savedSnapshot, setSavedSnapshot] = useState<string | null>(null);
  // The preferences answer the form was filled from; it is filled once, never over edits.
  const [seeded, setSeeded] = useState(false);
  const [isBillingActionLoading, setIsBillingActionLoading] = useState(false);
  usePageRestored(() => setIsBillingActionLoading(false));
  const [canCancelTransfer, setCanCancelTransfer] = useState(false);
  const [billingInterval, setBillingInterval] = useState<BillingInterval>("month");
  // Picked in the desktop app. It only preselects; checkout still starts with a click here.
  const [desktopChoice, setDesktopChoice] = useState<ReturnType<typeof desktopPlan>>(null);
  const desktopChoiceRef = useRef<HTMLDivElement>(null);
  const desktopChoiceShown = useRef(false);
  // Back from checkout: wait for the paid plan, then thank them on the plan card.
  const [celebration, setCelebration] = useState<"waiting" | "show" | null>(null);
  const [awaitsCustomPlan, setAwaitsCustomPlan] = useState(false);
  const { data: session, isPending, refetch: refetchSession } = useSession();
  const userId = session?.user?.id;
  const queryClient = useQueryClient();
  const [billingSummary, updateBillingSummary] = useBillingSummary(Boolean(userId));
  const fontsQuery = useQuery({ queryKey: createOptionKeys.fonts, queryFn: fetchFonts });
  const availableFonts = fontsQuery.data ?? NO_FONTS;
  const preferencesQuery = usePreferences(userId);
  const firstLoad = preferencesQuery.isPending && !preferencesQuery.isFetched;
  if (preferencesQuery.data && !seeded) {
    const data = preferencesQuery.data;
    setSeeded(true);
    setFontFamily(data.fontFamily);
    setFontSize(data.fontSize);
    setFontColor(data.fontColor);
    setCompletionEmails(data.notifyOnCompletion ?? true);
    setPublishEmails(data.notifyOnPublish ?? false);
    setSavedSnapshot(preferencesSnapshot(data));
  }
  const socialAccess = useSocialAccess(Boolean(session?.user));
  const { teams, teamsAvailable } = useWorkspace(Boolean(session?.user));
  const t = useTranslations("settings");
  const common = useTranslations("common");
  const tLang = useTranslations("language");
  const plans = useBillingPlanText();

  const paidPlans = getPublicBillingPlans();
  const teamConfig = getTeamBillingConfig();
  const isTeamWorkspace = billingSummary?.workspace_type === "team";
  const upgradeState = getUpgradeState(billingSummary);
  // A yearly subscriber stays yearly; a monthly one may have picked yearly in the desktop app.
  const requestedInterval = desktopChoice && desktopChoice.plan === upgradeState?.nextPlan?.id ? desktopChoice.interval : "month";
  const upgradeInterval = billingSummary?.billing_interval === "year" ? "year" : requestedInterval;
  const paymentNeedsUpdate = upgradeState?.needsPayment ?? false;
  const currentPaidPlan = paidPlans.find((plan) => plan.id === billingSummary?.plan);

  // Stripe sends people back here after checkout or a plan change.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const choice = desktopPlan(params);
    if (choice) {
      setDesktopChoice(choice);
      setBillingInterval(choice.interval);
    }
    const outcome = params.get("billing");
    if (outcome === "success" || outcome === "upgraded" || outcome === "custom") setCelebration("waiting");
    if (outcome === "custom") setAwaitsCustomPlan(true);
    if (outcome) {
      params.delete("billing");
      const query = params.toString();
      window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`);
    }
  }, []);

  // Stripe's webhook can land a moment after the redirect, so look again for a
  // few seconds. If the plan still isn't paid, fall back to a plain toast.
  const hasBoughtPlan = awaitsCustomPlan ? isCustomSummary : isPaidSummary;
  const awaitingPaidPlan = celebration === "waiting" && billingSummary !== null && !hasBoughtPlan(billingSummary);
  const paidPlanPoll = useAwaitPaidPlan(awaitingPaidPlan, hasBoughtPlan);
  const polledSummary = paidPlanPoll.data;
  const pollExhausted = paidPlanPoll.exhausted;

  useEffect(() => {
    if (celebration !== "waiting" || !billingSummary) return;
    if (hasBoughtPlan(billingSummary)) {
      setCelebration("show");
      document.getElementById("plan")?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    if (polledSummary && hasBoughtPlan(polledSummary)) {
      // Everything showing the plan (the shell too) picks it up.
      queryClient.setQueryData(billingSummaryKey, polledSummary);
      return;
    }
    if (pollExhausted) {
      setCelebration(null);
      toast.success(t("toasts.ready"));
    }
  }, [celebration, billingSummary, polledSummary, pollExhausted, hasBoughtPlan, queryClient, t]);

  // The plan section only exists once the summary is in, so the #plan anchor can't scroll by itself.
  const planShown = Boolean(billingSummary?.monetization_enabled) && !isPending && !firstLoad;
  useEffect(() => {
    if (!desktopChoice || !planShown || desktopChoiceShown.current) return;
    desktopChoiceShown.current = true;
    const target = desktopChoiceRef.current;
    (target ?? document.getElementById("plan"))?.scrollIntoView({ block: "center" });
    target?.querySelector("button")?.focus({ preventScroll: true });
  }, [desktopChoice, planShown]);

  const handlePlanChange = async (plan: BillingPlanId, interval: BillingInterval) => {
    setIsBillingActionLoading(true);
    try {
      await startUpgrade(plan, "settings", interval);
    } catch (upgradeError) {
      toast.error(upgradeError instanceof Error ? upgradeError.message : plans.t("checkoutError"));
      setIsBillingActionLoading(false);
    }
  };

  // Load available fonts from backend and inject them into the page
  useEffect(() => {
    if (fontsQuery.data) injectFontFaces(fontsQuery.data);
  }, [fontsQuery.data]);

  const handleBillingAction = async (selectedPlan?: BillingPlanId) => {
    if (!billingSummary?.monetization_enabled) return;

    const isPaid = isPaidSummary(billingSummary);

    if (!isPaid) {
      // Checkout goes through startUpgrade so a remembered creator code is applied.
      try {
        setIsBillingActionLoading(true);
        track("billing_checkout_started", { plan: billingSummary.plan, selected_plan: selectedPlan });
        await startUpgrade(selectedPlan ?? "pro", "settings", billingInterval);
      } catch (billingError) {
        setError(billingError instanceof Error ? billingError.message : t("plan.actionFailed"));
        setIsBillingActionLoading(false);
      }
      return;
    }

    try {
      setIsBillingActionLoading(true);
      const response = await fetch("/api/billing/portal", { method: "POST" });
      const responseText = await response.text();
      let data: { url?: string; error?: string; code?: string } = {};
      if (responseText) {
        try {
          data = JSON.parse(responseText);
        } catch {
          data = { error: responseText };
        }
      }

      if (!response.ok || !data.url) {
        setCanCancelTransfer(data.code === "billing_transfer_pending");
        throw new Error(data.error || t("plan.actionFailed"));
      }

      track("billing_portal_opened", { plan: billingSummary.plan });
      window.location.href = data.url;
    } catch (billingError) {
      setError(billingError instanceof Error ? billingError.message : t("plan.actionFailed"));
    } finally {
      setIsBillingActionLoading(false);
    }
  };

  const [cancelOpen, setCancelOpen] = useState(false);

  const savePreferences = useMutation({
    mutationFn: async (preferences: UserPreferences) => {
      const response = await fetch('/api/preferences', {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(preferences),
      });

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || t("save.failed"));
      }
      return preferences;
    },
    onMutate: () => {
      setError(null);
      setSuccess(false);
    },
    onSuccess: (saved) => {
      track("preferences_saved");
      queryClient.setQueryData(settingsKeys.preferences(userId ?? ""), saved);
      setSavedSnapshot(preferencesSnapshot(saved));
      setSuccess(true);
      setTimeout(() => setSuccess(false), 3000);
    },
    onError: (error) => {
      console.error('Error saving preferences:', error);
      setError(error instanceof Error ? error.message : t("save.failed"));
    },
  });
  const isLoading = savePreferences.isPending;

  const handleSavePreferences = () => {
    savePreferences.mutate({
      fontFamily,
      fontSize,
      fontColor,
      notifyOnCompletion: completionEmails,
      notifyOnPublish: publishEmails,
    });
  };

  if (isPending || (session?.user && firstLoad)) {
    return (
      <div role="status" aria-label={common("loading")} className={cn(PAGE_NARROW, "space-y-6")}>
        <Skeleton className="h-9 w-40" />
        {[0, 1, 2].map((key) => <Skeleton key={key} className="h-40 w-full rounded-2xl" />)}
      </div>
    );
  }

  if (!session?.user) {
    // Rebuilt from the two checked values, so nothing else in the link gets through sign-in.
    const signInHref = desktopChoice
      ? signInPath(`/settings?desktopPlan=${desktopChoice.plan}&interval=${desktopChoice.interval}#plan`)
      : "/sign-in";
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-[32px] font-[620] leading-tight tracking-[-0.04em] sm:text-4xl">{t("signInRequired.title")}</h1>
        <p className="mb-8 mt-3 text-muted-foreground">{t("signInRequired.body")}</p>
        <Link href={signInHref}>
          <Button size="lg">{t("signInRequired.action")}</Button>
        </Link>
      </div>
    );
  }

  const dirty = savedSnapshot !== null && savedSnapshot !== JSON.stringify([fontFamily, fontSize, fontColor, completionEmails, publishEmails]);
  // The save bar only appears once there's something to save (and briefly to confirm it).
  const showSaveBar = dirty || isLoading || success;
  const minuteLimit = billingSummary?.minute_limit ?? null;
  const usageMinutes = billingSummary?.usage_minutes ?? 0;
  const usagePct = minuteLimit ? Math.min(100, (usageMinutes / minuteLimit) * 100) : 0;
  // Monthly Stripe subscribers can move to yearly billing for the same plan.
  const canSwitchToYearly =
    currentPaidPlan &&
    !billingSummary?.custom_plan &&
    billingSummary?.subscription_provider === "stripe" &&
    billingSummary.billing_interval === "month" &&
    !billingSummary.cancel_at;

  const currentPlanName = billingSummary?.custom_plan ? t("plan.custom") : plans.planName(billingSummary?.plan);
  const switchChosen = desktopChoice?.interval === "year" && desktopChoice.plan === currentPaidPlan?.id;

  const offer = pickCancellationOffer({
    eligible: billingSummary?.subscription_provider === "stripe" &&
      billingSummary.subscription_status === "active" && !billingSummary.cancel_at &&
      !isTeamWorkspace && !paymentNeedsUpdate && !canCancelTransfer && !billingSummary.custom_plan,
    currentPlan: currentPaidPlan,
    nextPlan: upgradeState?.nextPlan,
    interval: billingSummary?.billing_interval,
    usagePct,
  });
  // The summary's period end is the paid period only for active monthly plans;
  // yearly plans report the current month of minutes there.
  const accessUntil = billingSummary?.subscription_status === "active" && billingSummary.billing_interval === "month"
    ? billingSummary.period_end ?? null
    : null;

  return (
    <main className={cn(PAGE_NARROW, showSaveBar && "pb-32")}>
      <PageHeader title={t("title")} />

      <div className="mt-10 space-y-14">
        <PageSection id="account" title={t("emailChange.title")}>
          <div className="space-y-6">
            <EmailChangeSection
              email={session.user.email}
              emailVerified={session.user.emailVerified}
              onChanged={() => void refetchSession()}
            />
            <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
              <p className="text-sm font-medium">{tLang("label")}</p>
              <LanguageSwitcher />
            </div>
          </div>
        </PageSection>

        {billingSummary?.monetization_enabled && (
          <PageSection id="plan" tour="settings-plan" title={t("plan.title")}>
            <div className="space-y-4">
              <UpgradeThankYou
                active={celebration === "show"}
                planName={currentPlanName}
                minutes={minuteLimit === null ? null : plans.formatMinutes(minuteLimit)}
                resolution={billingSummary.output_short_side ? `${billingSummary.output_short_side}p` : null}
                onClose={() => setCelebration(null)}
              >
                <div className="h-full rounded-xl bg-card shadow-surface p-4">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <p className="font-semibold">
                      {currentPlanName}
                      {billingSummary.subscription_status !== "active" && <span className="ml-2 text-xs font-normal capitalize text-muted-foreground">{billingSummary.subscription_status}</span>}
                    </p>
                    <p className="text-sm tabular-nums text-muted-foreground">
                      {minuteLimit === null ? t("plan.usageMinutes", { used: usageMinutes }) : t("plan.usageMinutesOf", { used: usageMinutes, limit: minuteLimit })}
                    </p>
                  </div>
                  {minuteLimit !== null && (
                    <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-foreground/10"><div className="h-full rounded-full bg-brand" style={{ width: `${usagePct}%` }} /></div>
                  )}
                  <p className="mt-2 text-xs text-muted-foreground">
                    {billingSummary.subscription_provider === "grant" && billingSummary.trial_ends_at
                      ? common("grantExpiry", { date: new Date(billingSummary.trial_ends_at).toLocaleString() })
                      : paymentNeedsUpdate && !upgradeState?.isPaid
                      ? t("paymentFailed.paused")
                      : !upgradeState?.isPaid
                      ? t("plan.noneYet")
                      : minuteLimit === null
                      ? t("plan.minutesThisMonth", { used: usageMinutes })
                      : upgradeState.atLimit
                      ? (upgradeState.resetsOn
                        ? t("plan.allUsedRefresh", { limit: plans.formatMinutes(minuteLimit), date: upgradeState.resetsOn })
                        : t("plan.allUsedPeriod", { limit: plans.formatMinutes(minuteLimit) }))
                      : (upgradeState.resetsOn
                        ? t("plan.leftRefresh", { left: plans.formatMinutes(Math.max(minuteLimit - usageMinutes, 0)), date: upgradeState.resetsOn })
                        : t("plan.leftPeriod", { left: plans.formatMinutes(Math.max(minuteLimit - usageMinutes, 0)) }))}
                  </p>
                  {upgradeState?.isPaid && billingSummary.output_short_side && (
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {billingSummary.legacy_hd
                        ? t("plan.clipsResolutionLegacy", { resolution: `${billingSummary.output_short_side}p` })
                        : t("plan.clipsResolution", { resolution: `${billingSummary.output_short_side}p` })}
                      {billingSummary.subscription_provider !== "grant" && billingSummary.billing_interval === "year" ? ` · ${t("plan.billedYearly")}` : ""}
                    </p>
                  )}
                </div>
              </UpgradeThankYou>

              {billingSummary.cancel_at && billingSummary.subscription_provider === "stripe" && (
                <SubscriptionCancelBanner
                  cancelAt={billingSummary.cancel_at}
                  onRestarted={() => updateBillingSummary({ cancel_at: null })}
                />
              )}

              {paymentNeedsUpdate && <PaymentFailedBanner teamId={isTeamWorkspace ? billingSummary.team_id : undefined} />}

              {isTeamWorkspace ? (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-card shadow-surface p-4">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-semibold">
                      {t("plan.teamWorkspaceTitle", {
                        team: billingSummary.team_name || common("plans.team"),
                      })}
                    </p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t("plan.teamWorkspaceBody")}
                    </p>
                  </div>
                  <Button asChild size="sm">
                    <Link href="/settings/team">{t("plan.manageTeam")}</Link>
                  </Button>
                </div>
              ) : isPaidSummary(billingSummary) ? (
                billingSummary.subscription_provider === "apple" ? (
                  <p className="rounded-lg bg-muted px-3 py-2 text-sm text-muted-foreground">{t("plan.appStore")}</p>
                ) : (
                  <div className="space-y-3">
                    {!paymentNeedsUpdate && upgradeState?.nextPlan && (
                      <div ref={desktopChoice?.plan === upgradeState.nextPlan.id ? desktopChoiceRef : undefined}>
                        <UpgradeNudge
                          className={cn(desktopChoice?.plan === upgradeState.nextPlan.id && CHOSEN)}
                          title={
                            currentPaidPlan
                              ? t(
                                  upgradeState.nextPlan.resolution !== currentPaidPlan.resolution && !billingSummary.legacy_hd
                                    ? "plan.upgradeMultiplierHd"
                                    : "plan.upgradeMultiplier",
                                  {
                                    multiplier: formatRatio(upgradeState.nextPlan.minuteLimit / currentPaidPlan.minuteLimit),
                                    resolution: upgradeState.nextPlan.resolution,
                                    plan: plans.planName(upgradeState.nextPlan.id),
                                  },
                                )
                              : t("plan.upgradeMore", { plan: plans.planName(upgradeState.nextPlan.id) })
                          }
                          description={t("plan.upgradeDescription", {
                            price: planPrice(upgradeState.nextPlan, upgradeInterval),
                            period: plans.t(upgradeInterval === "year" ? "perYear" : "perMonth"),
                            minutes: plans.formatMinutes(upgradeState.nextPlan.minuteLimit),
                            resolution: upgradeState.nextPlan.resolution,
                            length: plans.formatMinutes(upgradeState.nextPlan.youtubeMaxMinutes),
                          })}
                          action={t("plan.upgrade")}
                          onAction={() => handlePlanChange(upgradeState.nextPlan!.id, upgradeInterval)}
                          loading={isBillingActionLoading}
                        />
                      </div>
                    )}
                    {!paymentNeedsUpdate && canSwitchToYearly && annualMonthsFree(currentPaidPlan) > 0 && (
                      <div ref={switchChosen ? desktopChoiceRef : undefined}>
                        <UpgradeNudge
                          className={cn(switchChosen && CHOSEN)}
                          title={t("plan.switchYearlyTitle", { count: annualMonthsFree(currentPaidPlan) })}
                          description={t("plan.switchYearlyDescription", {
                            price: currentPaidPlan.priceAnnual,
                            monthly: annualMonthlyEquivalent(currentPaidPlan),
                          })}
                          action={t("plan.switch")}
                          onAction={() => handlePlanChange(currentPaidPlan.id, "year")}
                          loading={isBillingActionLoading}
                        />
                      </div>
                    )}
                    {billingSummary.subscription_provider === "affiliate" ? (
                      <p className="rounded-lg bg-muted px-3 py-2 text-sm text-muted-foreground">{t("plan.affiliate")}</p>
                    ) : (
                      <Button type="button" variant="outline" onClick={() => handleBillingAction()} disabled={isBillingActionLoading}>
                        {isBillingActionLoading ? t("plan.loading") : t("plan.manage")}
                      </Button>
                    )}
                    {billingSummary.subscription_provider === "stripe" && !billingSummary.cancel_at &&
                      !canCancelTransfer && ["active", "trialing", "past_due"].includes(billingSummary.subscription_status) && (
                      <Button type="button" variant="ghost" disabled={isBillingActionLoading} onClick={() => setCancelOpen(true)}>
                        {t("plan.transferCancel")}
                      </Button>
                    )}
                    {!paymentNeedsUpdate && <CustomPlanCodeField />}
                  </div>
                )
              ) : paymentNeedsUpdate ? null : (
                <div className="grid gap-3 sm:grid-cols-2">
                  <BillingIntervalToggle
                    className="justify-self-start sm:col-span-2"
                    value={billingInterval}
                    onChange={setBillingInterval}
                    plan={paidPlans[0]}
                  />
                  {paidPlans.map((plan) => (
                    <div key={plan.id} ref={desktopChoice?.plan === plan.id ? desktopChoiceRef : undefined} className="grid">
                      <button
                        type="button"
                        onClick={() => handleBillingAction(plan.id)}
                        disabled={isBillingActionLoading}
                        className={cn(
                          "rounded-2xl bg-card shadow-surface p-5 text-left transition-colors hover:bg-accent disabled:opacity-60",
                          plan.highlighted && "bg-accent",
                          desktopChoice?.plan === plan.id && CHOSEN,
                        )}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="text-sm font-semibold">{plans.planName(plan.id)}</span>
                          {plan.highlighted && <span className="text-xs text-muted-foreground">{plans.t("mostPopular")}</span>}
                        </span>
                        <span className="mt-1 block text-2xl font-bold tracking-tight">
                          {billingInterval === "year" && annualMonthsFree(plan) > 0 && (
                            <span className="mr-1.5 text-sm font-normal text-muted-foreground line-through">${annualFullPrice(plan)}</span>
                          )}
                          ${planPrice(plan, billingInterval)}
                          <span className="text-xs font-normal text-muted-foreground">
                            {billingInterval === "year" ? plans.t("perYear") : plans.t("perMonth")}
                          </span>
                        </span>
                        {billingInterval === "year" && (
                          <span className="block text-xs text-muted-foreground">
                            {t("plan.monthlyEquivalentYearly", { price: annualMonthlyEquivalent(plan) })}
                          </span>
                        )}
                        <span className="mt-3 block space-y-1.5">
                          {plans.highlights(plan).map((highlight) => (
                            <span key={highlight} className="flex items-start gap-1.5 text-xs text-muted-foreground">
                              <CheckIcon className="mt-0.5 size-3 shrink-0" />{highlight}
                            </span>
                          ))}
                          {plans.comingSoon(plan) && (
                            <span className="flex items-start gap-1.5 text-xs text-muted-foreground/80">
                              <ClockIcon className="mt-0.5 size-3 shrink-0" />
                              <span>{plans.comingSoon(plan)} <ComingSoonTag /></span>
                            </span>
                          )}
                        </span>
                        <span className={cn("mt-4 flex h-9 items-center justify-center rounded-lg text-sm font-medium", plan.highlighted ? "bg-primary text-primary-foreground" : "bg-foreground/[0.06]")}>
                          {isBillingActionLoading ? t("plan.openingCheckout") : t("plan.choose", { name: plans.planName(plan.id) })}
                        </span>
                      </button>
                    </div>
                  ))}
                  {teamsAvailable && <Link
                    href="/settings/team"
                    className="group flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-card shadow-surface p-5 transition-colors hover:bg-accent sm:col-span-2"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <TeamIcon className="size-4 text-muted-foreground" />
                        <span className="text-sm font-semibold">{common("plans.team")}</span>
                        <span className="text-xs text-muted-foreground tabular-nums">
                          {billingInterval === "year"
                            ? t("plan.teamPriceYearly", {
                                price: teamConfig.priceAnnual,
                                extraPrice: teamConfig.seatPriceAnnual,
                              })
                            : t("plan.teamPriceMonthly", {
                                price: teamConfig.priceMonthly,
                                extraPrice: teamConfig.seatPriceMonthly,
                              })}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {t("plan.teamSummary", {
                          seats: teamConfig.includedSeats,
                          hours: Math.round(teamConfig.baseMinuteLimit / 60),
                          extraHours: Math.round(teamConfig.extraSeatMinuteLimit / 60),
                        })}
                      </p>
                    </div>
                    <span className="inline-flex items-center gap-1 text-xs font-medium text-foreground">
                      {t("plan.createTeamCta")}
                      <ChevronRightIcon className="size-3.5 transition-transform group-hover:translate-x-0.5" />
                    </span>
                  </Link>}
                  <CreatorCodeField className="justify-self-start sm:col-span-2" />
                  <CustomPlanCodeField className="justify-self-start sm:col-span-2" />
                </div>
              )}
            </div>
          </PageSection>
        )}
        {error && (
          <Alert className="border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40">
            <AlertIcon className="h-4 w-4 text-red-500" />
            <AlertDescription className="text-sm text-red-700 dark:text-red-300">
              {error}
              {canCancelTransfer && <Button type="button" variant="outline" className="ml-3" disabled={isBillingActionLoading} onClick={() => setCancelOpen(true)}>{t("plan.transferCancel")}</Button>}
            </AlertDescription>
          </Alert>
        )}

        {!seeded ? (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-card shadow-surface p-5">
            <p className="text-sm">{t("loadFailed")}</p>
            <Button
              variant="outline"
              disabled={preferencesQuery.isFetching}
              onClick={() => void preferencesQuery.refetch()}
            >
              {preferencesQuery.isFetching && <LoadingIcon aria-hidden className="size-4 animate-spin" />}
              {t("retryLoad")}
            </Button>
          </div>
        ) : (
          <>
            <PageSection tour="settings-captions" title={t("captions.title")} description={t("captions.description")}>
              <div className="grid gap-6 sm:grid-cols-[minmax(0,1fr)_150px]">
                <div className="space-y-5">
                  <div className="space-y-2">
                    <Label htmlFor="caption-default-font" className="text-sm">{t("captions.font")}</Label>
                    <Select value={fontFamily} onValueChange={setFontFamily} disabled={isLoading}>
                      <SelectTrigger id="caption-default-font" className="w-full"><SelectValue placeholder={t("captions.selectFont")} /></SelectTrigger>
                      <SelectContent>
                        {availableFonts.map((font) => (
                          <FontSelectOption key={font.name} font={font} />
                        ))}
                        {availableFonts.length === 0 && <FontSelectOption font={{ name: "TikTokSans-Regular", display_name: "TikTok Sans Regular", scope: "system" }} />}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <Label className="text-sm">{t("captions.size")}</Label>
                      <span className="text-xs tabular-nums text-muted-foreground">{fontSize}px</span>
                    </div>
                    <Slider value={[fontSize]} onValueChange={(value) => setFontSize(value[0])} max={48} min={12} step={2} disabled={isLoading} aria-label={t("captions.fontSize")} />
                  </div>

                  <div className="space-y-2">
                    <Label className="text-sm">{t("captions.color")}</Label>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {["#FFFFFF", "#000000", "#FFD700", "#FF6B6B", "#4ECDC4", "#45B7D1"].map((color) => (
                        <button
                          key={color}
                          type="button"
                          onClick={() => setFontColor(color)}
                          disabled={isLoading}
                          title={color}
                          aria-label={t("captions.captionColor", { color })}
                          className={cn("size-8 rounded-full border-2 transition-transform hover:scale-110 disabled:cursor-not-allowed", fontColor.toUpperCase() === color ? "border-foreground" : "border-border")}
                          style={{ backgroundColor: color }}
                        />
                      ))}
                      <label className="relative size-8 cursor-pointer overflow-hidden rounded-full border-2 border-dashed border-border" title={t("captions.customColor")}>
                        <input type="color" value={fontColor} onChange={(e) => setFontColor(e.target.value)} disabled={isLoading} className="absolute inset-0 cursor-pointer opacity-0" aria-label={t("captions.customCaptionColor")} />
                        <span className="absolute inset-1 rounded-full bg-[conic-gradient(red,yellow,lime,cyan,blue,magenta,red)]" />
                      </label>
                      <Input
                        type="text"
                        value={fontColor}
                        onChange={(e) => setFontColor(e.target.value)}
                        disabled={isLoading}
                        placeholder="#FFFFFF"
                        aria-label={t("captions.captionColorHex")}
                        className="ml-1 h-8 w-24 font-mono text-xs"
                        pattern="^#[0-9A-Fa-f]{6}$"
                      />
                    </div>
                  </div>
                </div>

                <div className="relative mx-auto aspect-[9/16] w-full max-w-[150px] overflow-hidden rounded-xl bg-[radial-gradient(circle_at_50%_30%,oklch(0.5_0.008_260),oklch(0.2_0.005_260))]" aria-label={t("captions.preview")}>
                  <p
                    className="absolute inset-x-2 top-[70%] text-center font-bold leading-snug"
                    style={{
                      color: fontColor,
                      fontFamily: `'${fontFamily}', system-ui, sans-serif`,
                      fontSize: `${Math.max(Math.min(fontSize * 0.5, 18), 9)}px`,
                      textShadow: "0 2px 6px rgba(0,0,0,0.8), 0 0 2px rgba(0,0,0,0.9)",
                    }}
                  >
                    {t("captions.sample")}
                  </p>
                </div>
              </div>
            </PageSection>

            <PageSection title={t("notifications.title")}>
              <div className="space-y-4">
                <div className="flex items-center justify-between gap-4">
                  <Label htmlFor="completion-emails" className="text-sm">{t("notifications.emails")}</Label>
                  <Switch id="completion-emails" checked={completionEmails} onCheckedChange={setCompletionEmails} disabled={isLoading} />
                </div>
                {socialAccess === true && (
                  <div className="flex items-center justify-between gap-4">
                    <Label htmlFor="publish-emails" className="text-sm">{t("notifications.publishEmails")}</Label>
                    <Switch id="publish-emails" checked={publishEmails} onCheckedChange={setPublishEmails} disabled={isLoading} />
                  </div>
                )}
              </div>
            </PageSection>
          </>
        )}

        <ChatSettings />

        <nav className="-mx-4 space-y-1">
          {(teamsAvailable || teams.length > 0) && <SettingsLink href="/settings/team" title={t("links.teamTitle")} description={t("links.teamDescription")} />}
          {/* The desktop sidebar already lists these two. */}
          <SettingsLink href="/settings/api-keys" title={t("links.agentsTitle")} description={t("links.agentsDescription")} className="md:hidden" />
          {socialAccess === true && <SettingsLink href="/settings/social" title={t("links.socialTitle")} description={t("links.socialDescription")} className="md:hidden" />}
          <SettingsLink href="/settings/creator-program" title={t("links.creatorTitle")} description={t("links.creatorDescription")} />
        </nav>

        {billingSummary && (
          <CancelSubscriptionDialog
            open={cancelOpen}
            onOpenChange={setCancelOpen}
            plan={billingSummary.plan}
            accessUntil={accessUntil}
            billingInterval={billingSummary.subscription_status === "active" ? billingSummary.billing_interval : undefined}
            offer={offer}
            onReviewOffer={handlePlanChange}
            busy={isBillingActionLoading}
            onCancelled={() => {
              setCanCancelTransfer(false);
              setError(null);
              void queryClient.invalidateQueries({ queryKey: billingSummaryKey });
            }}
          />
        )}

        <DeleteAccountSection
          email={session.user.email}
          hasAppStoreSubscription={
            billingSummary?.subscription_provider === "apple" &&
            ["active", "trialing", "past_due"].includes(billingSummary.subscription_status)
          }
        />

        <section aria-labelledby="about-title">
          <h2 id="about-title" className="sr-only">{t("about.title")}</h2>
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>{t("about.credit")}</span>
            <a className="underline-offset-4 hover:text-foreground hover:underline" href={GITHUB_URL}>{t("about.repository")}</a>
            <a className="underline-offset-4 hover:text-foreground hover:underline" href={DEFAULT_SITE_URL}>supoclip.com</a>
          </p>
        </section>
      </div>

      {showSaveBar && (
        <div className="fixed inset-x-0 bottom-[calc(4rem+var(--activity-bar,0rem)+env(safe-area-inset-bottom))] z-30 flex justify-center px-4 pb-4 pointer-events-none md:bottom-0 md:pb-6 md:pl-64">
          <div className="pointer-events-auto flex w-full max-w-3xl animate-in fade-in slide-in-from-bottom-4 duration-200 items-center justify-between gap-4 rounded-2xl bg-popover/95 px-4 py-3 shadow-float backdrop-blur max-md:mr-14">
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              {success ? <><CheckIcon className="size-4 text-emerald-600" />{t("save.saved")}</>
                : <><span className="size-2 rounded-full bg-brand" />{t("save.unsaved")}</>}
            </p>
            <Button onClick={handleSavePreferences} disabled={isLoading}>
              {isLoading ? <><LoadingIcon className="size-4 animate-spin" />{t("save.saving")}</> : t("save.button")}
            </Button>
          </div>
        </div>
      )}
    </main>
  );
}

function SettingsLink({ href, title, description, className }: { href: string; title: string; description: string; className?: string }) {
  return (
    <Link href={href} className={cn("group flex items-center gap-4 rounded-xl px-4 py-3 transition-colors hover:bg-muted", className)}>
      <span className="min-w-0 flex-1">
        <span className={cn("block", SECTION_TITLE)}>{title}</span>
        <span className="mt-0.5 block text-sm text-muted-foreground">{description}</span>
      </span>
      <ChevronRightIcon className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
    </Link>
  );
}

/** 2.5 → "2.5", 3 → "3". */
function formatRatio(ratio: number) {
  const rounded = Math.round(ratio * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}
