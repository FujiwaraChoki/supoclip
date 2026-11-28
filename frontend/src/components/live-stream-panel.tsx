"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";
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

/**
 * A row in the composer, under the pasted link, once the server says it is live: how much of it
 * to clip and whether to keep clipping, each with its own label. The composer's button submits.
 */
export function LiveStreamPanel({ offer, choice, onChoiceChange, onUpgrade, busy }: {
  offer: LiveOffer;
  choice: LiveChoice;
  onChoiceChange: (choice: LiveChoice) => void;
  onUpgrade: () => void;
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
        <p className="mt-1 text-sm text-muted-foreground">
          {t("locked")}{" "}
          <button type="button" onClick={onUpgrade} className="font-medium text-foreground underline-offset-2 hover:underline">{t("seeCreator")}</button>
        </p>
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
