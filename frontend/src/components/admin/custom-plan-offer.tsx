"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export type CustomPlanOffer = {
  id: string;
  code: string;
  priceCents: number;
  minutes: number;
  redeemed: boolean;
};

/** Price and minutes for one account, and the code that account redeems in Settings. */
export function CustomPlanOffer({ userId, name, offers }: { userId: string; name: string; offers: CustomPlanOffer[] }) {
  const t = useTranslations("admin.customPlan");
  const router = useRouter();
  const [price, setPrice] = useState("");
  const [minutes, setMinutes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const open = offers.find((offer) => !offer.redeemed);

  async function send(method: "POST" | "DELETE", body: object) {
    setBusy(true);
    setError(false);
    try {
      const response = await fetch(`/api/admin/users/${userId}/custom-plan`, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (response.ok) {
        setPrice("");
        setMinutes("");
      } else {
        setError(true);
      }
      router.refresh();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  const terms = (offer: CustomPlanOffer) =>
    t("terms", { price: (offer.priceCents / 100).toFixed(2), minutes: offer.minutes });

  return (
    <form
      className="space-y-3 border-b p-5 text-sm"
      onSubmit={(event) => {
        event.preventDefault();
        void send("POST", { priceCents: Math.round(Number(price) * 100), minutes: Number(minutes) });
      }}
    >
      <h3 className="font-semibold">{t("title")}</h3>
      {offers.filter((offer) => offer.redeemed).map((offer) => (
        <p key={offer.id} className="text-muted-foreground">{terms(offer)} · {t("redeemed")}</p>
      ))}
      {open ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-muted px-3 py-2">
          <div className="min-w-0 flex-1">
            <p className="font-mono font-medium">{open.code}</p>
            <p className="text-xs text-muted-foreground">{terms(open)} · {t("waiting")}</p>
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void navigator.clipboard.writeText(open.code).then(() => toast.success(t("copied")), () => {})}
          >
            {t("copy")}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => { if (window.confirm(t("confirm", { name }))) void send("DELETE", { id: open.id }); }}
          >
            {t("revoke")}
          </Button>
        </div>
      ) : (
        <fieldset className="space-y-3" disabled={busy}>
          <div className="grid gap-3 sm:grid-cols-2">
            <label>{t("price")}
              <Input className="mt-1" type="number" inputMode="decimal" min={1} max={10000} step="0.01" required value={price} onChange={(event) => setPrice(event.target.value)} />
            </label>
            <label>{t("minutes")}
              <Input className="mt-1" type="number" inputMode="numeric" min={1} max={1000000} step={1} required value={minutes} onChange={(event) => setMinutes(event.target.value)} />
            </label>
          </div>
          <p className="text-xs text-muted-foreground">{t("hint")}</p>
          <Button type="submit" size="sm">{t("create")}</Button>
        </fieldset>
      )}
      {error && <p role="alert" className="text-destructive">{t("error")}</p>}
    </form>
  );
}
