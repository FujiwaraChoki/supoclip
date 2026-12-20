import { getPublicBillingPlans } from "@/lib/billing-plans";

export const sources = {
  SupoClip: "/#pricing",
  OpusClip: "https://www.opus.pro/pricing",
  "2short.ai": "https://2short.ai/",
  Klap: "https://klap.app/pricing",
};

type Plan = { vendor: keyof typeof sources; name: string; price: number; limit: number };

export const plans: Plan[] = [
  ...getPublicBillingPlans().map(plan => ({
    vendor: "SupoClip" as const, name: plan.name, price: Number(plan.priceMonthly), limit: plan.minuteLimit,
  })),
  { vendor: "OpusClip", name: "Starter", price: 15, limit: 150 },
  { vendor: "OpusClip", name: "Pro", price: 29, limit: 300 },
  { vendor: "2short.ai", name: "Lite", price: 9.9, limit: 300 },
  { vendor: "2short.ai", name: "Pro", price: 19.9, limit: 900 },
  { vendor: "2short.ai", name: "Premium", price: 49.9, limit: 3000 },
  { vendor: "Klap", name: "Basic", price: 29, limit: 100 },
  { vendor: "Klap", name: "Pro", price: 59, limit: 300 },
  { vendor: "Klap", name: "Pro+", price: 189, limit: 1000 },
];

plans.sort((first, second) => first.price - second.price);

export function estimate(minutes: number) {
  const supo = plans.find(plan => plan.vendor === "SupoClip" && plan.limit >= minutes);
  const starter = plans.find(plan => plan.vendor === "OpusClip" && plan.name === "Starter")!;
  const pro = plans.find(plan => plan.vendor === "OpusClip" && plan.name === "Pro")!;
  const packs = Math.ceil(minutes / pro.limit);
  const opus = minutes <= starter.limit ? starter : packs <= 15 ? {
    ...pro, name: `Pro × ${packs}`, price: pro.price * packs, limit: pro.limit * packs,
  } : undefined;
  return { supo, opus };
}
