"use client";

import { useEffect, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { CodeIcon, ExternalIcon, GithubIcon, MonitorIcon, PhoneIcon, PlugIcon, PlusIcon } from "@/components/icons";
import { PricingSection } from "@/components/landing-combined/pricing-section";
import { StudioMock } from "@/components/landing/editor-section";
import { LiveClipStage } from "@/components/landing/live-clipping-section";
import { WeekCalendar } from "@/components/landing/publish-section";
import { CreatorOfferBanner } from "@/components/marketing/creator-offer-banner";
import { DesktopAppPicture } from "@/components/marketing/desktop-app-picture";
import { SaleNote, SalePill } from "@/components/marketing/sale";
import { SiteFooter } from "@/components/marketing/site-footer";
import { Button } from "@/components/ui/button";
import { intlLocale } from "@/i18n/config";
import { trackEvent } from "@/lib/analytics";
import { isLandingOnlyModeEnabled } from "@/lib/app-flags";
import { getLandingFaqs } from "@/lib/landing-faq";
import { savePendingGeneration } from "@/lib/pending-generation";
import { SELF_HOSTING_GUIDE_HREF } from "@/lib/marketing-links";
import { APP_STORE_URL, GITHUB_URL, HOSTED_APP_URL } from "@/lib/site";
import { cn } from "@/lib/utils";
import { AgentChat } from "./agent";
import { Anatomy } from "./anatomy";
import { CutStage } from "./cut-stage";
import { still, STUDIO_CLIPS } from "./episodes";
import { CTA, DISPLAY, Heading, MONO, MONO_ACCENT, SECTION } from "./kit";
import { LinkForm } from "./link-form";
import { Look } from "./look";
import { Make } from "./make";
import { Sources } from "./sources";
import { StartDialog } from "./start-dialog";
import { Tiles } from "./tiles";
import { TypedExamples } from "./typed-examples";
import { ClipWall } from "./wall";

/** Rounded down, December 2026: accounts on supoclip.com and stars on the public repository. */
const SIGNED_UP = 99_000;
const STARS = 4_500;

const NAV = [
  { href: "#how-it-works", key: "howItWorks" },
  { href: "#editor", key: "editor" },
  { href: "#pricing", key: "pricing" },
  { href: "#faq", key: "faq" },
] as const;

/** The calendar: one picture per post, from Monday. */
const WEEK = ["space-1", "space-2", "space-3", "octopus-1", "mars-5", "octopus-3", "mars-2", "mars-1"].map(still);

const EVERYWHERE = [
  { key: "phone", icon: PhoneIcon, href: APP_STORE_URL },
  { key: "desktop", icon: MonitorIcon, href: "/downloads" },
  { key: "assistants", icon: PlugIcon, href: `${GITHUB_URL}/tree/main/mcp` },
  { key: "api", icon: CodeIcon, href: `${GITHUB_URL}/blob/main/docs/api-reference.md` },
  { key: "selfHost", icon: GithubIcon, href: SELF_HOSTING_GUIDE_HREF },
] as const;

/**
 * The second challenger (docs/landing-experiment.md). Most visitors decide on the first screen, so it shows
 * a real episode being cut into finished clips under the link field, and the account is made in a dialog.
 */
export default function FootageLanding() {
  const authEnabled = !isLandingOnlyModeEnabled;
  const t = useTranslations("marketing");
  const number = new Intl.NumberFormat(intlLocale(useLocale()));
  const [start, setStart] = useState<{ open: boolean; url: string | null }>({ open: false, url: null });

  const begin = (url: string | null) => {
    // The create form picks the link up after sign-up, also when that goes through the email link.
    if (url) savePendingGeneration({ url, fileName: null, durationSeconds: null, live: false, plan: "pro" });
    trackEvent("landing_signup_opened", { with_link: url !== null });
    setStart({ open: true, url });
  };

  // On phones the bar at the bottom already is this button.
  const again = authEnabled && (
    <div className="mt-12 flex justify-center max-md:hidden">
      <button type="button" onClick={() => begin(null)} className={cn("h-12 rounded-full px-7 font-semibold", CTA)}>{t("footage.hero.cta")}</button>
    </div>
  );

  return (
    <div className={cn("min-h-screen bg-background text-foreground", MONO)} data-landing="footage">
      {authEnabled && <CreatorOfferBanner />}
      <Header authEnabled={authEnabled} onStart={() => begin(null)} />
      <main>
        <section className="overflow-x-clip pb-12 pt-22 md:pb-16 md:pt-26">
          <div className="mx-auto flex max-w-6xl flex-col items-center px-5 text-center sm:px-8">
            <div className="mb-5 empty:hidden"><SalePill /></div>
            <h1 className={cn(DISPLAY, "text-[clamp(2.4rem,11.2vw,3.5rem)] leading-[0.98] tracking-[-0.045em] sm:text-[clamp(3.5rem,min(8.4vw,10.5svh),6.5rem)]")}>
              {t.rich("footage.hero.title", { mark: (text) => <span className="block">{text}</span> })}
            </h1>
            <p className="mt-5 max-w-[54rem] text-lg leading-snug text-balance text-muted-foreground sm:text-xl">{t("footage.hero.body")}</p>
            <LinkForm authEnabled={authEnabled} onStart={begin} className="mt-6 w-full max-w-xl sm:mt-7" />
            <Sources lead={t("footage.hero.sources")} className="mt-5" />
            <p className="mt-3 text-sm text-muted-foreground">
              {t("footage.hero.note")}
              {authEnabled && <>{" "}<button type="button" onClick={() => begin(null)} className="font-medium text-foreground underline underline-offset-4">{t("footage.hero.upload")}</button></>}
            </p>
          </div>
          <div className="mt-5 sm:mt-7"><CutStage /></div>
          <ul className="mx-auto mt-8 flex max-w-6xl flex-wrap justify-center gap-x-10 gap-y-3 px-5 text-sm text-muted-foreground">
            <li><strong className="font-semibold text-foreground tabular-nums">{number.format(SIGNED_UP)}+</strong> {t("footage.proof.people")}</li>
            <li><a href={GITHUB_URL} target="_blank" rel="noopener noreferrer" className="hover:text-foreground"><strong className="font-semibold text-foreground tabular-nums">{number.format(STARS)}+</strong> <span className="underline underline-offset-2">{t("footage.proof.stars")}</span></a></li>
            <li>{t("footage.proof.watermark")}</li>
          </ul>
        </section>

        <Anatomy />
        <ClipWall />

        <Make>{again}</Make>
        <Look />

        <section id="editor" className={cn(SECTION, "scroll-mt-8 border-t")}>
          <div className="mx-auto max-w-6xl">
            <Heading title={t("footage.editor.title")} center />
            <div className={cn("mt-10", MONO_ACCENT)}><StudioMock clips={STUDIO_CLIPS} /></div>
            <div className="mx-auto mt-6 max-w-2xl">
              <TypedExamples examples={(["one", "two", "three"] as const).map((key) => t(`footage.editor.examples.${key}`))} />
            </div>
          </div>
        </section>

        <section id="live" className={cn(SECTION, "scroll-mt-8 border-t bg-canvas")}>
          <div className="mx-auto grid max-w-6xl items-center gap-10 lg:grid-cols-2 lg:gap-16">
            <div>
              <Heading title={t("footage.live.title")} body={t("footage.live.body")} />
              <Sources lead={t("footage.hero.sources")} className="mt-6 w-fit rounded-full border bg-background px-5 py-2.5 text-sm [&>span:first-child]:sr-only" />
              <p className="mt-4 text-sm text-muted-foreground">{t("footage.live.plan")}</p>
            </div>
            {/* Black and grey here too: the stage marks what is live in red. */}
            <div className="min-w-0 [--color-red-500:var(--foreground)] [--color-red-600:#000] lg:order-first"><LiveClipStage /></div>
          </div>
        </section>

        <section id="agent" className={cn(SECTION, "scroll-mt-8 border-t")}>
          <div className="mx-auto max-w-6xl">
            <Heading title={t("footage.agent.title")} body={t("footage.agent.plan")} center />
            <div className="mt-10"><AgentChat /></div>
          </div>
          <div className="mx-auto mt-20 max-w-6xl md:mt-28">
            <Heading title={t("footage.week.title")} body={t("footage.week.body")} center />
            <div className={cn("mt-10 min-w-0", MONO_ACCENT)}><WeekCalendar posters={WEEK} /></div>
            {again}
          </div>
        </section>

        <section id="features" className={cn(SECTION, "scroll-mt-8 border-t bg-canvas")}>
          <div className="mx-auto max-w-6xl">
            <Heading title={t("footage.rest.title")} center />
            <Tiles />
            {again}
          </div>
        </section>

        <section id="apps" className={cn(SECTION, "scroll-mt-8 border-t")}>
          <div className="mx-auto max-w-6xl">
            <Heading title={t("footage.everywhere.title")} />
            <div className="mt-10 grid items-center gap-10 lg:grid-cols-[3fr_2fr] lg:gap-14">
              <DesktopAppPicture alt={t("desktop.pictureAlt")} />
              <ul className="divide-y border-y">
                {EVERYWHERE.map(({ key, icon: Icon, href }) => (
                  <li key={key} className="flex gap-4 py-4">
                    <Icon className="mt-0.5 size-5 shrink-0" />
                    <a href={href} {...(href.startsWith("/") ? {} : { target: "_blank", rel: "noopener noreferrer" })} className="font-semibold tracking-tight underline decoration-foreground/25 underline-offset-4 hover:decoration-foreground">{t(`footage.everywhere.items.${key}`)}</a>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        <PricingSection authEnabled={authEnabled} texts="footage.pricing" />
        <div className="max-md:hidden"><SaleNote /></div>

        <section id="faq" className={cn(SECTION, "scroll-mt-8")}>
          <div className="mx-auto grid max-w-6xl gap-8 lg:grid-cols-[2fr_3fr] lg:gap-14">
            <div>
              <Heading title={t("footage.faq.title")} />
              <Link href="/faq" className="mt-4 inline-block text-sm font-medium underline underline-offset-4">{t("footage.faq.viewAll")}</Link>
            </div>
            <div className="divide-y border-y">
              {getLandingFaqs(t).map((faq) => (
                <details key={faq.key} className="group">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-6 py-4.5 text-left font-medium [&::-webkit-details-marker]:hidden">
                    {faq.question}
                    <PlusIcon large className="size-5 shrink-0 text-muted-foreground transition-transform duration-300 group-open:rotate-45" />
                  </summary>
                  <p className="pb-5 pr-10 leading-relaxed text-muted-foreground">{faq.answer}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        <section className={cn(SECTION, "border-t bg-canvas")}>
          <div className="mx-auto flex max-w-3xl flex-col items-center text-center">
            <h2 className={cn(DISPLAY, "text-3xl leading-[1.06] sm:text-5xl")}>{t("footage.end.title")}</h2>
            <LinkForm authEnabled={authEnabled} onStart={begin} className="mt-8 w-full max-w-xl" />
            <p className="mt-3 text-sm text-muted-foreground">{t("footage.hero.note")}</p>
            <a href={GITHUB_URL} target="_blank" rel="noopener noreferrer" className="mt-8 flex items-center gap-2 text-sm font-medium underline underline-offset-4"><GithubIcon className="size-4" />{t("footage.end.selfHost")}</a>
          </div>
        </section>
      </main>
      <SiteFooter />
      {authEnabled && (
        <>
          <PhoneBar onStart={() => begin(null)} />
          <StartDialog open={start.open} url={start.url} onOpenChange={(open) => setStart((now) => ({ ...now, open }))} />
        </>
      )}
    </div>
  );
}

/** On phones the button stays within reach once the link field has scrolled away. */
function PhoneBar({ onStart }: { onStart: () => void }) {
  const t = useTranslations("marketing.footage.hero");
  const [shown, setShown] = useState(false);

  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const visible = new Set<Element>();
    const observer = new IntersectionObserver((entries) => {
      for (const { target, isIntersecting } of entries) {
        if (isIntersecting) visible.add(target);
        else visible.delete(target);
      }
      setShown(visible.size === 0);
    });
    document.querySelectorAll("[data-link-form], footer").forEach((element) => observer.observe(element));
    return () => observer.disconnect();
  }, []);

  return (
    <div inert={!shown} className={cn("fixed inset-x-0 bottom-0 z-40 border-t bg-background p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] transition-transform duration-300 md:hidden", !shown && "translate-y-full")}>
      <button type="button" onClick={onStart} className={cn("h-12 w-full rounded-full font-semibold", CTA)}>{t("cta")}</button>
    </div>
  );
}

function Header({ authEnabled, onStart }: { authEnabled: boolean; onStart: () => void }) {
  const t = useTranslations("marketing.nav");
  return (
    <header className="fixed inset-x-0 top-0 z-50 bg-background/95 backdrop-blur-lg">
      <nav className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 sm:px-8 xl:px-0">
        <Link href="/" className="flex items-center gap-2">
          <Image src="/logo.png" alt="" width={24} height={24} className="rounded-md dark:invert" />
          <span className="font-display text-[17px] font-bold tracking-tight">SupoClip</span>
        </Link>
        <div className="hidden items-center gap-1 md:flex">
          {NAV.map(({ href, key }) => <a key={key} href={href} className="rounded-full px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground">{t(key)}</a>)}
        </div>
        <div className="flex items-center gap-1">
          {authEnabled ? (
            <>
              <Button asChild variant="ghost" size="sm" className="rounded-full"><Link href="/sign-in">{t("signIn")}</Link></Button>
              {/* On phones the link field and the bar at the bottom already are the button. */}
              <Button type="button" size="sm" onClick={onStart} className={cn("rounded-full px-4 max-md:hidden", CTA)}>{t("getStarted")}</Button>
            </>
          ) : (
            <Button asChild size="sm" className={cn("rounded-full px-4", CTA)}>
              <a href={HOSTED_APP_URL} target="_blank" rel="noopener noreferrer">{t("openHosted")}<ExternalIcon className="size-3.5" /></a>
            </Button>
          )}
        </div>
      </nav>
    </header>
  );
}
