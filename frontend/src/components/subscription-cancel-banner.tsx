"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AlertIcon, LoadingIcon } from "@/components/icons";
import { toast } from "sonner";
import { track } from "@/lib/datafast";

import { Alert, AlertDescription } from "@/components/ui/alert";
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

interface SubscriptionCancelBannerProps {
  cancelAt: string;
  onRestarted?: () => void;
  className?: string;
}

export function SubscriptionCancelBanner({
  cancelAt,
  onRestarted,
  className,
}: SubscriptionCancelBannerProps) {
  const t = useTranslations("settings");
  const locale = useLocale();
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRestarting, setIsRestarting] = useState(false);

  const cancelDate = new Date(cancelAt).toLocaleDateString(undefined, {
    month: "long",
    day: "numeric",
    year: "numeric",
  });

  const handleRestart = async () => {
    setIsRestarting(true);
    try {
      const res = await fetch("/api/billing/resume", { method: "POST" });
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        throw new Error(data?.error || t("cancel.restartFailed"));
      }
      toast.success(t("cancel.restarted"));
      track("subscription_restarted", {});
      onRestarted?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("cancel.genericError"));
    } finally {
      setIsRestarting(false);
    }
  };

  const handleSubmitReason = async () => {
    if (!reason.trim()) return;
    setIsSubmitting(true);
    try {
      const res = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: "cancellation", message: reason.trim(), page_url: window.location.pathname, locale }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        throw new Error(data?.detail || t("cancel.feedbackFailed"));
      }
      toast.success(t("cancel.thanks"));
      track("feedback_submitted", { category: "cancellation" });
      setReason("");
      setFeedbackOpen(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("cancel.genericError"));
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <>
      <Alert className={`border-amber-200 bg-amber-50 dark:border-amber-900/60 dark:bg-amber-950/40 ${className ?? ""}`}>
        <AlertIcon className="h-4 w-4 text-amber-600" />
        <AlertDescription className="text-sm text-amber-900 dark:text-amber-100">
          <span>
            {t.rich("cancel.scheduled", {
              date: cancelDate,
              strong: (chunks) => <span className="font-medium">{chunks}</span>,
            })}
          </span>
          <span className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
            <button
              type="button"
              onClick={() => setFeedbackOpen(true)}
              className="font-semibold underline underline-offset-2"
            >
              {t("cancel.why")}
            </button>
            <button
              type="button"
              onClick={handleRestart}
              disabled={isRestarting}
              className="inline-flex items-center gap-1 font-semibold underline underline-offset-2 disabled:opacity-60"
            >
              {isRestarting && <LoadingIcon className="h-3 w-3 animate-spin" />}
              {t("cancel.restart")}
            </button>
          </span>
        </AlertDescription>
      </Alert>

      <Dialog open={feedbackOpen} onOpenChange={setFeedbackOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("cancel.dialogTitle")}</DialogTitle>
            <DialogDescription>{t("cancel.dialogBody")}</DialogDescription>
          </DialogHeader>
          <Textarea
            placeholder={t("cancel.placeholder")}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={4}
            maxLength={2000}
          />
          <DialogFooter>
            <Button
              onClick={handleSubmitReason}
              disabled={!reason.trim() || isSubmitting}
            >
              {isSubmitting ? <LoadingIcon className="h-4 w-4 animate-spin" /> : t("cancel.send")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
