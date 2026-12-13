"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { ArrowLeft, Check, ChevronRight, Loader2, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { useBillingPlanText } from "@/components/billing/upgrade-prompt";
import { annualMonthlyEquivalent, planPrice, type BillingInterval, type BillingPlanId } from "@/lib/billing-plans";
import { cancellationReasonLimit, type CancellationOffer } from "@/lib/cancellation-feedback";
import { track } from "@/lib/datafast";
import { cn } from "@/lib/utils";

type Step = "feedback" | "offer" | "confirm";

interface CancelSubscriptionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Plan id being cancelled ("pro" or "scale"), for the confirmation copy. */
  plan: string;
  /** End of the paid period when it is known exactly; otherwise the copy stays general. */
  accessUntil: string | null;
  billingInterval: BillingInterval | undefined;
  offer: CancellationOffer | null;
  /** Opens Stripe to review the offer. It never submits the cancellation. */
  onReviewOffer: (plan: BillingPlanId, interval: BillingInterval) => void;
  /** True while another billing action (opening Stripe) is running. */
  busy: boolean;
  onCancelled: () => void;
}

/**
 * Cancelling renewal in three steps: a required written reason, one relevant
 * offer (skipped when there is none), then a confirmation that says what the
 * subscriber keeps. The draft survives Back, a failed request and closing the
 * dialog; it is cleared only once the cancellation went through.
 */
export function CancelSubscriptionDialog({
  open,
  onOpenChange,
  plan,
  accessUntil,
  billingInterval,
  offer,
  onReviewOffer,
  busy,
  onCancelled,
}: CancelSubscriptionDialogProps) {
  const t = useTranslations("settings.plan");
  const creator = useTranslations("common.creator");
  const plans = useBillingPlanText();
  const locale = useLocale();
  const [currentStep, setStep] = useState<Step>("feedback");
  const [reason, setReason] = useState("");
  const [showRequired, setShowRequired] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [failed, setFailed] = useState(false);
  const reasonRef = useRef<HTMLTextAreaElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const ids = useId();
  const reasonId = `${ids}-reason`;
  const hintId = `${ids}-hint`;
  const errorId = `${ids}-error`;

  const steps: Step[] = offer ? ["feedback", "offer", "confirm"] : ["feedback", "confirm"];
  // A refreshed billing summary can take the offer away mid-flow; carry on to confirmation.
  const step: Step = currentStep === "offer" && !offer ? "confirm" : currentStep;
  const index = steps.indexOf(step);
  const trimmed = reason.trim();
  const locked = submitting || busy;

  // Closing goes back to the first step for next time; the written draft stays.
  const close = () => {
    if (submitting) return;
    setStep("feedback");
    setFailed(false);
    onOpenChange(false);
  };

  // Move focus to what the new step is about, so keyboard and screen reader users follow along.
  useEffect(() => {
    if (!open) return;
    const frame = requestAnimationFrame(() => {
      if (step === "feedback") reasonRef.current?.focus();
      else headingRef.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [open, step]);

  const goTo = (next: Step) => {
    setFailed(false);
    setStep(next);
    if (next === "offer" && offer) track("cancellation_offer_shown", { offer: offer.kind, plan: offer.plan.id });
  };

  const continueFromFeedback = () => {
    if (!trimmed) {
      setShowRequired(true);
      reasonRef.current?.focus();
      return;
    }
    goTo(offer ? "offer" : "confirm");
  };

  const cancel = async () => {
    if (!trimmed || locked) return;
    setSubmitting(true);
    setFailed(false);
    try {
      const response = await fetch("/api/billing/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: trimmed }),
      });
      if (!response.ok) throw new Error(String(response.status));
      track("subscription_cancelled", { plan, offer: offer?.kind ?? "none" });
      setReason("");
      setShowRequired(false);
      setStep("feedback");
      onCancelled();
      onOpenChange(false);
      toast.success(t("transferCancelSuccess"));
    } catch {
      setFailed(true);
    } finally {
      setSubmitting(false);
    }
  };

  const reviewOffer = () => {
    if (!offer || locked) return;
    track("cancellation_offer_reviewed", { offer: offer.kind, plan: offer.plan.id });
    onReviewOffer(offer.plan.id, offer.interval);
  };

  const planName = plans.planName(plan);
  const accessDate = accessUntil ? formatDate(accessUntil, locale) : null;
  const accessLine = accessDate
    ? t("cancelFlow.accessUntil", { plan: planName, date: accessDate })
    : billingInterval === "year"
      ? t("cancelFlow.accessUntilYear", { plan: planName })
      : t("cancelFlow.accessUntilPeriod", { plan: planName });

  const stepLabels: Record<Step, string> = {
    feedback: t("cancelFlow.stepFeedback"),
    offer: t("cancelFlow.stepOffer"),
    confirm: t("cancelFlow.stepConfirm"),
  };
  const offerText = offer && (offer.kind === "smaller"
    ? {
        title: creator("smaller"),
        detail: `${t(offer.interval === "year" ? "offerAnnual" : "offerMonthly", { price: planPrice(offer.plan, offer.interval) })} · ${offer.plan.resolution} · ${creator("smallerDetail", { minutes: plans.formatMinutes(offer.plan.minuteLimit) })}`,
      }
    : offer.kind === "upgrade"
    ? {
        title: t("creatorCapacity", { plan: plans.planName(offer.plan.id), minutes: plans.formatMinutes(offer.plan.minuteLimit) }),
        detail: `${t(offer.interval === "year" ? "offerAnnual" : "offerMonthly", { price: planPrice(offer.plan, offer.interval) })} · ${offer.plan.resolution}`,
      }
    : {
        title: t("saveAnnual", { amount: offer.savings.toFixed(2), plan: plans.planName(offer.plan.id) }),
        detail: t("switchYearlyDescription", { price: offer.plan.priceAnnual, monthly: annualMonthlyEquivalent(offer.plan) }),
      });

  const title = {
    feedback: t("cancelFlow.feedbackTitle"),
    offer: t("cancelFlow.offerTitle"),
    confirm: t("cancelFlow.confirmTitle"),
  }[step];
  const description = {
    feedback: t("cancelFlow.feedbackBody"),
    offer: t("cancelFlow.offerBody"),
    confirm: t("cancelFlow.confirmBody"),
  }[step];

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) onOpenChange(true);
        else close();
      }}
    >
      <DialogContent
        className="max-h-[calc(100dvh-2rem)] max-w-lg overflow-y-auto"
        onEscapeKeyDown={(event) => submitting && event.preventDefault()}
        onPointerDownOutside={(event) => submitting && event.preventDefault()}
        data-ph-no-capture
      >
        <StepProgress
          steps={steps.map((key) => stepLabels[key])}
          index={index}
          label={t("cancelFlow.progress")}
          status={t("cancelFlow.stepOf", { current: index + 1, total: steps.length })}
        />

        <DialogHeader>
          <DialogTitle ref={headingRef} tabIndex={-1} className="leading-snug outline-none">
            {title}
          </DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        {step === "feedback" && (
          <form
            id={`${ids}-feedback`}
            className="space-y-2"
            noValidate
            onSubmit={(event) => {
              event.preventDefault();
              continueFromFeedback();
            }}
          >
            <label htmlFor={reasonId} className="text-sm font-medium">
              {t("cancelReason")}
            </label>
            <Textarea
              id={reasonId}
              ref={reasonRef}
              rows={5}
              required
              aria-required
              aria-invalid={showRequired && !trimmed}
              aria-describedby={showRequired && !trimmed ? `${hintId} ${errorId}` : hintId}
              maxLength={cancellationReasonLimit}
              placeholder={t("cancelFlow.placeholder")}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                  event.preventDefault();
                  continueFromFeedback();
                }
              }}
              className="min-h-28 resize-y"
              data-ph-no-capture
            />
            <div className="flex items-start justify-between gap-3 text-xs">
              <p id={errorId} role="alert" className="text-destructive">
                {showRequired && !trimmed ? t("cancelFlow.reasonRequired") : null}
              </p>
              <p id={hintId} className="shrink-0 tabular-nums text-muted-foreground">
                {t("cancelFlow.characters", { count: reason.length, limit: cancellationReasonLimit })}
              </p>
            </div>
          </form>
        )}

        {step === "offer" && offer && (
          <section
            aria-labelledby={`${ids}-offer`}
            className="rounded-xl border border-emerald-600/25 bg-emerald-500/5 p-4"
          >
            <div className="flex gap-3">
              <Sparkles aria-hidden className="mt-0.5 size-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
              <div className="min-w-0">
                <p id={`${ids}-offer`} className="text-sm font-semibold">{offerText?.title}</p>
                <p className="mt-1 text-sm text-muted-foreground">{offerText?.detail}</p>
                <p className="mt-2 text-xs text-muted-foreground">{t("cancelFlow.offerNote")}</p>
                <Button type="button" size="sm" className="mt-3" disabled={locked} onClick={reviewOffer}>
                  {busy && <Loader2 aria-hidden className="size-4 animate-spin" />}
                  {busy ? t("openingCheckout") : t("reviewStripe")}
                  {!busy && <ChevronRight aria-hidden className="size-4" />}
                </Button>
              </div>
            </div>
          </section>
        )}

        {step === "confirm" && (
          <div className="space-y-4">
            <ul className="space-y-2.5 rounded-xl border bg-muted/40 p-4 text-sm">
              {[accessLine, t("cancelFlow.noRenewal"), t("cancelFlow.restart")].map((line) => (
                <li key={line} className="flex gap-2.5">
                  <Check aria-hidden className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
                  <span>{line}</span>
                </li>
              ))}
            </ul>
            <div className="rounded-xl border p-4">
              <div className="flex items-center justify-between gap-3">
                <p className="text-sm font-medium">{t("cancelFlow.yourFeedback")}</p>
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-auto p-0"
                  disabled={submitting}
                  onClick={() => goTo("feedback")}
                >
                  {t("cancelFlow.edit")}
                </Button>
              </div>
              <p className="mt-1.5 whitespace-pre-wrap break-words text-sm text-muted-foreground" data-ph-no-capture>
                {trimmed}
              </p>
            </div>
            {failed && (
              <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
                {t("cancelFlow.failed")}
              </p>
            )}
          </div>
        )}

        <DialogFooter className="gap-2 sm:items-center">
          {step === "feedback" ? (
            <Button type="button" variant="ghost" onClick={close}>
              {t("cancelFlow.keep")}
            </Button>
          ) : (
            <Button
              type="button"
              variant="ghost"
              disabled={submitting}
              onClick={() => goTo(steps[index - 1])}
              className="sm:mr-auto"
            >
              <ArrowLeft aria-hidden className="size-4" />
              {t("cancelFlow.back")}
            </Button>
          )}
          {step === "feedback" && (
            <Button type="submit" form={`${ids}-feedback`}>
              {t("cancelFlow.next")}
              <ChevronRight aria-hidden className="size-4" />
            </Button>
          )}
          {step === "offer" && (
            <Button type="button" variant="outline" disabled={busy} onClick={() => goTo("confirm")}>
              {t("cancelFlow.continueToCancel")}
            </Button>
          )}
          {step === "confirm" && (
            <Button type="button" variant="destructive" disabled={locked} aria-busy={submitting} onClick={() => void cancel()}>
              {submitting && <Loader2 aria-hidden className="size-4 animate-spin" />}
              {submitting ? t("cancelFlow.cancelling") : failed ? t("cancelFlow.retry") : t("transferCancel")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function StepProgress({ steps, index, label, status }: { steps: string[]; index: number; label: string; status: string }) {
  return (
    <nav aria-label={label} className="pr-8">
      <p className="text-xs font-medium text-muted-foreground">{status}</p>
      <ol className="mt-2 flex gap-1.5">
        {steps.map((name, position) => (
          <li key={name} aria-current={position === index ? "step" : undefined} className="min-w-0 flex-1">
            <span
              aria-hidden
              className={cn("block h-1 rounded-full transition-colors", position <= index ? "bg-foreground" : "bg-muted")}
            />
            <span
              className={cn(
                "mt-1.5 block truncate text-[11px]",
                position === index ? "font-medium text-foreground" : "text-muted-foreground",
              )}
            >
              {name}
            </span>
          </li>
        ))}
      </ol>
    </nav>
  );
}

function formatDate(value: string, locale: string): string | null {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(locale, { year: "numeric", month: "long", day: "numeric" });
}
