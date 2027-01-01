"use client";

import { useState } from "react";

import { Input } from "@/components/ui/input";
import type { PublicBillingPlan } from "@/lib/billing-plans";

const fields = ["Videos per month", "Minutes per video", "Drafts per video"];

export function ClipperPlanCalculator({ pro }: {
  pro: Pick<PublicBillingPlan, "minuteLimit" | "youtubeMaxMinutes" | "priceMonthly">;
}) {
  const [values, setValues] = useState(["4", "45", "12"]);
  const [count, length, drafts] = values.map(Number);
  const minutes = count * length;
  const clips = count * drafts;
  const plans = [
    { name: "SupoClip Pro", price: pro.priceMonthly, used: minutes, limit: pro.minuteLimit, unit: "minutes", maxLength: pro.youtubeMaxMinutes },
    { name: "OpusClip Starter", price: "15", used: minutes, limit: 150, unit: "credits", maxLength: 600 },
    { name: "Klap Basic", price: "29", used: clips, limit: 100, unit: "drafts", maxLength: 180 },
  ];

  return (
    <section aria-label="Monthly plan calculator" className="rounded-2xl border bg-muted/25 p-5 text-sm leading-6 sm:p-7">
      <div className="grid gap-4 sm:grid-cols-3">
        {fields.map((label, index) => (
          <label key={label} className="font-medium">{label}
            <Input type="number" required min={1} max={9999} value={values[index]} className="mt-1.5 h-11 bg-background tabular-nums"
              onChange={(event) => setValues(values.map((v, i) => i === index ? event.target.value : v))} />
          </label>
        ))}
      </div>
      <div aria-live="polite" className="mt-5 divide-y">
        {values.every((v) => Number.isInteger(+v) && +v >= 1 && +v <= 9999) ? plans.map(({ name, price, used, limit, unit, maxLength }) => (
          <div key={name} className="py-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <strong>{name} · ${price}/mo</strong>
              <span className="tabular-nums">{used} of {limit} {unit}</span>
            </div>
            <div aria-hidden className="my-2 h-1.5 overflow-hidden rounded-full bg-muted">
              <div className={used > limit || length > maxLength ? "h-full bg-amber-500" : "h-full bg-emerald-600"}
                style={{ width: Math.min(100, used / limit * 100) + "%" }} />
            </div>
            {length > maxLength ? `Over the ${maxLength}-minute limit per video`
              : used > limit ? `${used - limit} ${unit} over the monthly allowance` : "Within the listed limits"}
          </div>
        )) : <p>Enter whole numbers from 1 to 9,999 in all three fields.</p>}
      </div>
      <p className="border-t pt-4 text-xs leading-5">Estimate for one month of full-length imports, with no carryover, extra credits, discounts or reprocessing. Count every draft the tool generates, including the ones you discard.</p>
    </section>
  );
}
