"use client";

import { useState } from "react";
import { Input } from "@/components/ui/input";
import { estimate, plans, sources } from "./plans";

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

function Estimate({ minutes }: { minutes: number }) {
  if (!Number.isSafeInteger(minutes) || minutes < 1 || minutes > 100000) {
    return <p>Enter 1 to 100,000 whole minutes.</p>;
  }
  const { supo, opus } = estimate(minutes);
  const difference = supo && opus ? opus.price - supo.price : null;
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2">
        {([['SupoClip', supo], ['OpusClip', opus]] as const).map(([vendor, plan]) => (
          <div className="rounded-xl bg-muted p-5" key={vendor}>
            <h2>{vendor} {plan?.name}</h2>
            {plan ? <>
              <p className="my-2 text-3xl font-semibold">{money.format(plan.price)}<span className="text-base"> / mo</span></p>
              {plan.limit} source minutes included
            </> : <p>Beyond listed plans. Request a quote.</p>}
          </div>
        ))}
      </div>
      {difference !== null && <p className="mt-4 font-medium">
        {difference === 0 ? "Same monthly price." : `${difference > 0 ? "SupoClip" : "OpusClip"} costs ${money.format(Math.abs(difference))} less per month (${money.format(Math.abs(difference) * 12)} over 12 months).`}
      </p>}
    </>
  );
}

function Comparison({ budget }: { budget: string }) {
  const matches = plans.filter(plan => !budget || plan.price <= Number(budget));
  return (
    <>
      <p role="status" className="mb-3 text-sm">{matches.length} matching plans</p>
      <ul className="divide-y">
        {matches.map(plan => (
          <li key={`${plan.vendor}-${plan.name}`} className="grid grid-cols-2 items-center gap-1 py-4 sm:grid-cols-3">
            <strong>{plan.vendor} {plan.name}</strong>
            <span className="text-right tabular-nums">{money.format(plan.price)}/mo</span>
            <span className="col-span-2 text-sm text-muted-foreground sm:col-span-1 sm:text-right">
              {plan.limit} {plan.vendor === "Klap" ? "generated clips" : "source minutes"}/mo
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

export function Pricing({ calculator = false }: { calculator?: boolean }) {
  const [value, setValue] = useState(calculator ? "240" : "");
  return (
    <section className="space-y-5 rounded-2xl border p-5 md:p-8">
      <label className="block font-medium">
        {calculator ? "Source minutes per month" : "Maximum monthly budget (USD)"}
        <Input className="mt-2 max-w-xs" type="number" min={calculator ? 1 : 0} step={calculator ? 1 : 0.01}
          placeholder={calculator ? "240" : "Any budget"} value={value} onChange={event => setValue(event.target.value)} />
      </label>
      {calculator ? <div role="status"><Estimate minutes={Number(value)} /></div> : <Comparison budget={value} />}
      <div className="space-y-3 border-t pt-5 text-sm leading-6 text-muted-foreground">
        <p>Selected paid plans, USD before tax, billed monthly. Checked December 20, 2026. Excludes free tiers, discounts, add-ons and rollover. Check file limits and features before buying.</p>
        <p>One <a className="underline" href="https://help.opus.pro/docs/article/how-are-credits-consumed">OpusClip credit</a> per whole source minute for standard clipping.
          {calculator ? " Estimates use the lowest fitting listed plan and assume $29 per 300-minute Pro pack, up to 15 packs. Twelve months assumes unchanged usage, not annual billing." : " OpusClip Pro shows one pack. 2short.ai counts analysis time; Lite also caps fast exports at 60 minutes. Klap counts output clips, not input minutes."}</p>
        <p>Pricing sources: {Object.entries(sources).slice(0, calculator ? 2 : undefined).map(([name, href]) => (
          <a key={name} className="mr-3 inline-block underline" href={href}>{name}</a>
        ))}</p>
      </div>
    </section>
  );
}
