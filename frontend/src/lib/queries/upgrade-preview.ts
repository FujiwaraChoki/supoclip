"use client";

import { useQuery } from "@tanstack/react-query";

export type ProratedUpgradePrice = { prorated_amount: number; currency: string };

/**
 * What switching an existing Stripe subscription to `plan` costs for the rest of this billing
 * period (`/api/billing/upgrade-preview`, read-only). Null until known, when there is nothing
 * to preview (no Stripe subscription), or when Stripe can't say.
 */
export function useProratedUpgradePrice(plan: string | null): ProratedUpgradePrice | null {
  const query = useQuery({
    queryKey: ["billing", "upgrade-preview", plan],
    enabled: plan !== null,
    staleTime: 60_000,
    retry: false,
    queryFn: async (): Promise<ProratedUpgradePrice | null> => {
      const response = await fetch("/api/billing/upgrade-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan }),
      });
      if (!response.ok) return null;
      const data = (await response.json()) as { preview?: ProratedUpgradePrice | null };
      const preview = data.preview;
      return preview && Number.isFinite(preview.prorated_amount) && preview.prorated_amount > 0 && typeof preview.currency === "string"
        ? preview
        : null;
    },
  });
  return plan === null ? null : query.data ?? null;
}

/** Minor units (Stripe's cents) as a localized amount, e.g. 1403 usd → "$14.03". Null for an unknown currency. */
export function formatMoney(minorUnits: number, currency: string, locale: string): string | null {
  try {
    const format = new Intl.NumberFormat(locale, { style: "currency", currency: currency.toUpperCase() });
    const digits = format.resolvedOptions().maximumFractionDigits ?? 2;
    return format.format(minorUnits / 10 ** digits);
  } catch {
    return null;
  }
}
