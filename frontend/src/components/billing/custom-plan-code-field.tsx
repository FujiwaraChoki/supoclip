"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { LoadingIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { usePageRestored } from "@/hooks/use-page-restored";
import { startCustomPlan } from "@/lib/start-upgrade";
import { cn } from "@/lib/utils";

/** "Have a custom plan code?": the code we agreed with this account opens its checkout in Stripe. */
export function CustomPlanCodeField({ className }: { className?: string }) {
  const t = useTranslations("billing");
  const [isOpen, setIsOpen] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  usePageRestored(() => setBusy(false));

  const redeem = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await startCustomPlan(value);
    } catch (redeemError) {
      setError(redeemError instanceof Error && redeemError.message ? redeemError.message : t("customPlan.invalid"));
      setBusy(false);
    }
  };

  if (!isOpen) {
    return (
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className={cn("block text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline", className)}
      >
        {t("customPlan.prompt")}
      </button>
    );
  }

  return (
    <form onSubmit={redeem} className={cn("space-y-1.5", className)}>
      <div className="flex gap-2">
        <Input
          value={value}
          onChange={(event) => setValue(event.target.value)}
          placeholder={t("customPlan.placeholder")}
          aria-label={t("customPlan.placeholder")}
          maxLength={20}
          autoFocus
          className="h-8 w-52 font-mono text-sm uppercase placeholder:normal-case"
        />
        <Button type="submit" size="sm" variant="outline" disabled={!value.trim() || busy}>
          {busy ? <LoadingIcon className="size-3.5 animate-spin" /> : t("customPlan.apply")}
        </Button>
      </div>
      {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
    </form>
  );
}
