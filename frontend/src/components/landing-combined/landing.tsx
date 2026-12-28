"use client";

import Image from "next/image";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { ExternalIcon, GithubIcon, LiveIcon, PhoneIcon, PlugIcon, PlusIcon, SparklesIcon } from "@/components/icons";

import { DesktopSection } from "@/components/landing/desktop-section";
import { StudioMock } from "@/components/landing/editor-section";
import { WeekCalendar } from "@/components/landing/publish-section";
import { CreatorOfferBanner } from "@/components/marketing/creator-offer-banner";
import { SaleNote, SalePill } from "@/components/marketing/sale";
import { SiteFooter } from "@/components/marketing/site-footer";
import { Button } from "@/components/ui/button";
import { intlLocale } from "@/i18n/config";
import { isLandingOnlyModeEnabled } from "@/lib/app-flags";
import { getLandingFaqs } from "@/lib/landing-faq";
import { GITHUB_URL, HOSTED_APP_URL } from "@/lib/site";
import { cn } from "@/lib/utils";
import { FinishedClips } from "./finished-clips";
import { HeroDemo } from "./hero-demo";
import { CTA, DOTS, Heading, MONO, MONO_ACCENT, SECTION } from "./kit";
import { LinkField } from "./link-field";
import { PricingSection } from "./pricing-section";
import { SourceTile } from "./source-tile";
import { Steps } from "./steps";

/** Rounded down, December 2026: accounts on supoclip.com and stars on the public repository. */
const SIGNED_UP = 99_000;
const STARS = 4_500;

const NAV = [
  { href: "#how-it-works", key: "howItWorks" },
  { href: "#editor", key: "editor" },
  { href: "#pricing", key: "pricing" },
  { href: "#faq", key: "faq" },
] as const;

const MORE = [
  { key: "live", icon: LiveIcon },
  { key: "agent", icon: SparklesIcon },
  { key: "assistants", icon: PlugIcon },
  { key: "phone", icon: PhoneIcon },
] as const;

/**
 * The challenger in the landing test (docs/landing-experiment.md): a link field and a raw-to-finished
 * demo first, then steps, real clips, the editor, posting, prices and questions.
 */
export default function CombinedLanding() {
  const t = useTranslations("marketing");
  const number = new Intl.NumberFormat(intlLocale(useLocale()));
  const authEnabled = !isLandingOnlyModeEnabled;

  return (
    <div className={cn("min-h-screen bg-background text-foreground", MONO)} data-landing="combined">
      {authEnabled && <CreatorOfferBanner />}
      <Header authEnabled={authEnabled} />
      <main>
        <section className="relative px-5 pb-14 pt-24 sm:px-8 md:pt-28">
          <div aria-hidden className={cn(DOTS, "opacity-[0.05] mask-[linear-gradient(to_bottom,black,transparent_46rem)]")} />
          <div className="relative mx-auto flex max-w-4xl flex-col items-center text-center">
            <div className="mb-5 empty:hidden"><SalePill /></div>
            <SourceBadges />
            <h1 className="mt-6 font-display text-[2.2rem] font-bold leading-[1.04] tracking-[-0.035em] text-balance sm:text-[3.5rem] [&:lang(zh)]:tracking-normal sm:[&:lang(zh)]:break-keep">
              {t.rich("combined.hero.title", { mark: (text) => <span className="block text-muted-foreground/75">{text}</span> })}
            </h1>
            <p className="mt-5 max-w-[36rem] text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{t("combined.hero.body")}</p>
            <LinkField authEnabled={authEnabled} className="mt-7 w-full max-w-xl" />
            <p className="mt-3.5 text-sm text-muted-foreground">
              {authEnabled && <><Link href="/sign-up" className="font-medium text-foreground underline underline-offset-4">{t("combined.hero.upload")}</Link>{" · "}</>}
              {t("combined.hero.note")}
            </p>
          </div>
          <div className="relative mt-10"><HeroDemo /></div>
          <dl className="relative mx-auto mt-10 grid max-w-3xl grid-cols-3 gap-2 text-center sm:gap-4">
            {[
              { value: `${number.format(SIGNED_UP)}+`, label: t("combined.proof.people") },
              { value: `${number.format(STARS)}+`, label: t("combined.proof.stars"), href: GITHUB_URL },
              { value: "0", label: t("combined.proof.watermarks") },
            ].map(({ value, label, href }) => (
              <div key={label} className="flex flex-col-reverse justify-end">
                <dt className="mt-1 text-xs text-muted-foreground sm:text-sm">{href ? <a href={href} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-foreground">{label}</a> : label}</dt>
                <dd className="text-2xl font-semibold tracking-tight tabular-nums sm:text-3xl">{value}</dd>
              </div>
            ))}
          </dl>
        </section>

        <Steps />
        <FinishedClips />

        <section id="editor" className={cn(SECTION, "scroll-mt-8 border-y bg-canvas")}>
          <Heading title={t("combined.editor.title")} body={t("combined.editor.body")} />
          <div className={cn("mx-auto mt-10 max-w-5xl", MONO_ACCENT)}><StudioMock /></div>
          <p className="mt-4 text-center text-sm text-muted-foreground">{t("combined.editor.tryIt")}</p>
        </section>

        <section className={SECTION}>
          <div className="mx-auto grid max-w-6xl items-center gap-10 lg:grid-cols-[2fr_3fr] lg:gap-14">
            <div>
              <h2 className="font-display text-3xl font-bold leading-[1.08] tracking-tight text-balance sm:text-4xl [&:lang(zh)]:tracking-normal">{t("combined.week.title")}</h2>
              <p className="mt-3 text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{t("combined.week.body")}</p>
              {authEnabled && <Button asChild size="lg" className={cn("mt-6 h-12 rounded-full px-6", CTA)}><Link href="/sign-up">{t("combined.week.cta")}</Link></Button>}
            </div>
            <div className={cn("min-w-0", MONO_ACCENT)}><WeekCalendar /></div>
          </div>
          <dl className="mx-auto mt-16 grid max-w-6xl gap-x-8 gap-y-8 sm:grid-cols-2 lg:grid-cols-4">
            {MORE.map(({ key, icon: Icon }) => (
              <div key={key}>
                <dt className="font-semibold tracking-tight"><Icon className="mb-3 size-5 text-muted-foreground" />{t(`combined.more.${key}.title`)}</dt>
                <dd className="mt-1 text-sm leading-relaxed text-pretty text-muted-foreground">{t(`combined.more.${key}.body`)}</dd>
              </div>
            ))}
          </dl>
        </section>

        <DesktopSection />

        <PricingSection authEnabled={authEnabled} />
        <SaleNote />

        <section id="faq" className={cn(SECTION, "scroll-mt-8")}>
          <Heading title={t("combined.faq.title")} />
          <div className="mx-auto mt-8 max-w-3xl divide-y border-y">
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
          <p className="mt-6 text-center"><Link href="/faq" className="text-sm font-medium underline underline-offset-4">{t("combined.faq.viewAll")}</Link></p>
        </section>

        <section className="px-3 pb-20 sm:px-8 md:pb-24">
          <div className="mx-auto flex max-w-6xl flex-col items-center rounded-[2rem] bg-[oklch(0.147_0.004_49.25)] px-5 py-16 text-center text-white md:py-20">
            <h2 className="max-w-[22ch] font-display text-3xl font-bold leading-[1.08] tracking-tight text-balance sm:text-[2.75rem] [&:lang(zh)]:tracking-normal sm:[&:lang(zh)]:break-keep">{t("combined.end.title")}</h2>
            <LinkField authEnabled={authEnabled} className="mt-7 w-full max-w-xl" />
            <p className="mt-4 text-sm text-white/70">{t("combined.hero.note")}</p>
            <a href={GITHUB_URL} target="_blank" rel="noopener noreferrer" className="mt-6 flex items-center gap-2 text-sm font-medium text-white/80 underline underline-offset-4 hover:text-white"><GithubIcon className="size-4" />{t("combined.end.selfHost")}</a>
          </div>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}

/** Where a video can come from, as a small fan above the headline. */
function SourceBadges() {
  return (
    <div className="flex">
      <SourceTile source="youtube" className="z-10 ring-1 ring-border" />
      {(["twitch", "kick", "upload"] as const).map((source, i) => (
        <SourceTile key={source} source={source} className={cn("ring-4 ring-background", ["ml-1 z-[3] rotate-3", "-ml-1 z-[2] -rotate-3", "-ml-1 z-[1] rotate-6"][i])} />
      ))}
    </div>
  );
}

function Header({ authEnabled }: { authEnabled: boolean }) {
  const t = useTranslations("marketing.nav");
  return (
    <header className="fixed inset-x-0 top-0 z-50 bg-background/80 backdrop-blur-lg">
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
              <Button asChild variant="ghost" size="sm" className="rounded-full max-[22.5rem]:hidden"><Link href="/sign-in">{t("signIn")}</Link></Button>
              <Button asChild size="sm" className={cn("rounded-full px-4", CTA)}><Link href="/sign-up">{t("getStarted")}</Link></Button>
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
