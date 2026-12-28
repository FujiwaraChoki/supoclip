"use client";

import { useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { ArrowRightIcon, LoadingIcon, SparklesIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { formatMoney, useProratedUpgradePrice } from "@/lib/queries/upgrade-preview";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { liveWindowOptions, type LiveChoice, type LiveOffer } from "@/lib/live-clipping";

/** `1:36:12` / `24:05`: how long the stream has been live, or a second of it. */
export function streamClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = String(total % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

/** "30 minutes", "1 hour", "2 hours". */
function durationText(t: ReturnType<typeof useTranslations>, seconds: number): string {
  const minutes = Math.round(seconds / 60);
  return minutes % 60 === 0 ? t("hours", { count: minutes / 60 }) : t("minutes", { count: minutes });
}

/** What the composer's generate button does with this choice, for its label. */
export function useLiveSubmitLabel(offer: LiveOffer | null, choice: LiveChoice | null): string | null {
  const t = useTranslations("home.livePanel");
  if (!offer || !choice || !offer.canClipLive) return null;
  if (choice.follow) return t("submitFollow");
  const selected = liveWindowOptions(offer).find((option) => option.seconds === choice.windowSeconds);
  return selected?.wholeStream ? t("submitAll") : t("submitOnce", { duration: durationText(t, choice.windowSeconds) });
}

/** Straight to checkout for the plan that clips live (Creator), from the locked panel. */
export type LiveUpgrade = {
  /** Plan id checkout opens (Creator's is `scale`) and its display name. */
  plan: string;
  planName: string;
  /** An existing Stripe subscription: show what the switch costs for the rest of this period. */
  showProratedPrice: boolean;
  /** Opens checkout; rejects when it couldn't. `priceShown` is for analytics. */
  start: (priceShown: boolean) => Promise<void>;
};

/**
 * A row in the composer, under the pasted link, once the server says it is live: how much of it
 * to clip and whether to keep clipping, each with its own label. The composer's button submits.
 *
 * Without Creator it is the offer instead: what Creator does with this stream, the price of the
 * switch for Stripe subscribers, and a way to the channel's past broadcasts for those who'd rather not.
 */
export function LiveStreamPanel({ offer, choice, onChoiceChange, onUpgrade, upgrade, pastBroadcastsUrl, busy }: {
  offer: LiveOffer;
  choice: LiveChoice;
  onChoiceChange: (choice: LiveChoice) => void;
  /** Compare plans (the dialog); used when checkout can't open from here (App Store, teams). */
  onUpgrade: () => void;
  upgrade?: LiveUpgrade | null;
  /** A Twitch or Kick channel's past broadcasts, offered next to the upgrade. */
  pastBroadcastsUrl?: string | null;
  busy: boolean;
}) {
  const t = useTranslations("home.livePanel");
  const windowId = useId();
  const followId = useId();
  const options = liveWindowOptions(offer);
  const channel = offer.channel || t(`platforms.${offer.platform}`);

  return (
    <div data-testid="live-stream-panel" data-tour="live-panel" className="min-w-0 flex-1 py-1.5">
      <p className="text-sm">
        <span className="font-medium">{t("title", { channel })}</span>
        {offer.elapsedSeconds > 0 && (
          <span className="tabular-nums text-muted-foreground"> · {t("elapsed", { time: streamClock(offer.elapsedSeconds) })}</span>
        )}
      </p>

      {!offer.canClipLive ? (
        upgrade ? (
          <LiveUpsell channel={channel} upgrade={upgrade} pastBroadcastsUrl={pastBroadcastsUrl ?? null} busy={busy} />
        ) : (
          <p className="mt-1 text-sm text-muted-foreground">
            {t("locked")}{" "}
            <button type="button" onClick={onUpgrade} className="font-medium text-foreground underline-offset-2 hover:underline">{t("seeCreator")}</button>
          </p>
        )
      ) : options.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">{t("tooNew")}</p>
      ) : (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-5 gap-y-3 text-sm">
          <div className="flex items-center gap-2">
            <label htmlFor={windowId} className="text-muted-foreground">{t("windowLabel")}</label>
            <Select
              value={String(choice.windowSeconds)}
              onValueChange={(value) => onChoiceChange({ ...choice, windowSeconds: Number(value) })}
              disabled={busy}
            >
              <SelectTrigger id={windowId} size="sm" className="w-auto gap-2">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {options.map((option) => (
                  <SelectItem key={option.seconds} value={String(option.seconds)}>
                    {option.wholeStream ? t("wholeStream") : durationText(t, option.seconds)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex items-center gap-2">
            <Switch id={followId} checked={choice.follow} disabled={busy} onCheckedChange={(follow) => onChoiceChange({ ...choice, follow })} />
            <label htmlFor={followId}>{t("follow")}</label>
          </div>
        </div>
      )}
    </div>
  );
}

function LiveUpsell({ channel, upgrade, pastBroadcastsUrl, busy }: {
  channel: string;
  upgrade: LiveUpgrade;
  pastBroadcastsUrl: string | null;
  busy: boolean;
}) {
  const t = useTranslations("home.livePanel");
  const locale = useLocale();
  const [opening, setOpening] = useState(false);
  const [failed, setFailed] = useState(false);
  const prorated = useProratedUpgradePrice(upgrade.showProratedPrice ? upgrade.plan : null);
  const price = prorated ? formatMoney(prorated.prorated_amount, prorated.currency, locale) : null;
  const start = async () => {
    setOpening(true);
    setFailed(false);
    try {
      await upgrade.start(price !== null);
    } catch {
      setFailed(true);
      setOpening(false);
    }
  };
  return (
    <div data-testid="live-upsell" className="mt-1.5 text-sm">
      <p className="text-muted-foreground">{t("upsellBody", { plan: upgrade.planName })}</p>
      <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button type="button" size="sm" onClick={() => void start()} disabled={busy || opening} className="h-auto min-h-8 whitespace-normal bg-brand py-1.5 text-brand-foreground hover:bg-brand/90" data-testid="live-upgrade">
          {opening ? <LoadingIcon className="size-3.5 animate-spin" /> : <SparklesIcon className="size-3.5" />}
          {t("upgradeLive", { plan: upgrade.planName, channel })}
        </Button>
        {pastBroadcastsUrl && (
          <a href={pastBroadcastsUrl} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
            {t("pastBroadcasts")} <ArrowRightIcon className="size-3.5" />
          </a>
        )}
      </div>
      {price && <p data-testid="live-prorated" className="mt-2 text-xs text-muted-foreground">{t("prorated", { amount: price, plan: upgrade.planName })}</p>}
      {failed && <p role="alert" className="mt-2 text-xs text-red-600 dark:text-red-400">{t("checkoutFailed")}</p>}
    </div>
  );
}
