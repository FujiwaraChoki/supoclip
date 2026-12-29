"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { PlayIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

const MEDIA = "https://pub-314b53c7628942c2901e78d15a8ce0b7.r2.dev/launch/new-ui-v1";

export function RedesignFilm({ onDone, onDismiss }: { onDone: () => void; onDismiss: () => void }) {
  const t = useTranslations("tours");
  const player = useRef<HTMLVideoElement>(null);
  const [state, setState] = useState<"poster" | "watching" | "error">("poster");

  useEffect(() => {
    const video = player.current;
    return () => { if (video && !video.paused) video.pause(); };
  }, []);

  function watch() {
    const video = player.current;
    if (!video) return;
    // Keep the request and play() in the click handler so mobile browsers allow sound.
    video.src = `${MEDIA}/film.mp4`;
    setState("watching");
    void video.play().catch(() => setState("error"));
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onDismiss(); }}>
      <DialogContent showCloseButton={false} className="max-h-[92dvh] max-w-3xl gap-0 overflow-y-auto rounded-3xl border-0 p-0">
        <video
          ref={player}
          poster={`${MEDIA}/poster.webp`}
          preload="none"
          playsInline
          controls={state === "watching"}
          aria-label={t("redesign.intro.title")}
          className="aspect-video max-h-[58dvh] w-full bg-black object-contain"
          onError={() => setState("error")}
        />
        <div className="p-5 sm:p-6">
          <DialogTitle className="font-display text-2xl tracking-tight">{t("redesign.intro.title")}</DialogTitle>
          <DialogDescription className="mt-1.5">{t("redesign.intro.body")}</DialogDescription>
          {state === "error" && <p role="alert" className="mt-2 text-sm text-destructive">{t("redesign.error")}</p>}
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
            {state === "watching" ? (
              <a className="text-xs text-muted-foreground underline underline-offset-4" href={`${MEDIA}/credits.txt`} target="_blank" rel="noreferrer">
                {t("redesign.credits")}
              </a>
            ) : (
              <Button onClick={watch} size="lg" className="rounded-full">
                <PlayIcon aria-hidden />{t("redesign.watch")}
              </Button>
            )}
            <Button onClick={onDone} variant="secondary" size="lg" className="rounded-full">{t("done")}</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
