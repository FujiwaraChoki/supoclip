"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { DownloadIcon } from "@/components/icons";

import { DesktopAppPicture } from "@/components/marketing/desktop-app-picture";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

/** The desktop app, the same on both versions of the landing page so it does not tilt their test. */
export function DesktopSection() {
  const t = useTranslations("marketing.desktop");
  return (
    <section id="desktop" className="scroll-mt-24 overflow-hidden px-5 py-16 sm:px-8 md:py-24">
      <div className="mx-auto grid max-w-6xl items-center gap-10 lg:grid-cols-[2fr_3fr] lg:gap-14">
        <div>
          <Badge variant="secondary">{t("badge")}</Badge>
          <h2 className="mt-4 font-display text-3xl font-bold leading-[1.08] tracking-tight text-balance sm:text-4xl [&:lang(zh)]:tracking-normal">{t("title")}</h2>
          <p className="mt-3 text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{t("body")}</p>
          <Button asChild size="lg" variant="outline" className="mt-6 h-12 rounded-full bg-background px-6">
            <Link href="/downloads"><DownloadIcon className="size-4" />{t("cta")}</Link>
          </Button>
          <p className="mt-3 text-sm text-muted-foreground">{t("systems")}</p>
        </div>
        <DesktopAppPicture alt={t("pictureAlt")} />
      </div>
    </section>
  );
}
