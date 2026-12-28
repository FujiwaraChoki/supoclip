import type { Metadata } from "next";
import { headers } from "next/headers";
import Image from "next/image";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { DownloadIcon } from "@/components/icons";

import { DesktopAppPicture } from "@/components/marketing/desktop-app-picture";
import { DownloadLink } from "@/components/marketing/download-link";
import { SiteFooter } from "@/components/marketing/site-footer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DESKTOP_SOURCE_URL, DESKTOP_SYSTEMS, desktopDownloadUrl, desktopSystem, latestDesktopVersion } from "@/lib/desktop-app";
import { pageAlternates } from "@/lib/seo";
import { APP_STORE_URL, getSiteUrl } from "@/lib/site";

const STEPS = ["1", "2", "3"] as const;
const INSTALL_ON_LINUX = "tar -xzf SupoClip-linux.tar.gz\n./supoclip-desktop-*/install.sh";
const LINK = "font-medium text-foreground underline underline-offset-4";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("downloads");
  const title = t("meta.title");
  const description = t("meta.description");
  const url = `${getSiteUrl()}/downloads`;
  const images = [{ url: "/desktop/app.webp", width: 1740, height: 1170, alt: t("pictureAlt") }];
  return {
    title: { absolute: title },
    description,
    alternates: pageAlternates("/downloads"),
    openGraph: { title, description, url, siteName: "SupoClip", type: "website", images },
    twitter: { card: "summary_large_image", title, description, images },
  };
}

export default async function DownloadsPage() {
  const t = await getTranslations("downloads");
  const version = await latestDesktopVersion();
  const userAgent = (await headers()).get("user-agent");
  const yours = desktopSystem(userAgent);
  const onIphone = /iphone/i.test(userAgent ?? "");
  const structuredData = {
    "@context": "https://schema.org",
    "@type": "SoftwareApplication",
    name: "SupoClip",
    applicationCategory: "MultimediaApplication",
    operatingSystem: "macOS 14, Windows 10, Linux",
    softwareVersion: version,
    downloadUrl: DESKTOP_SYSTEMS.map((system) => desktopDownloadUrl(system, version)),
    description: t("meta.description"),
    offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
  };

  return (
    <div className="min-h-screen bg-background text-foreground">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(structuredData).replace(/</g, "\\u003c") }} />
      <header className="border-b">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 sm:px-8 xl:px-0">
          <Link href="/" className="flex items-center gap-2">
            <Image src="/logo.png" alt="" width={24} height={24} className="rounded-md dark:invert" />
            <span className="font-display text-[17px] font-bold tracking-tight">SupoClip</span>
          </Link>
          <Button asChild size="sm" className="rounded-full px-4"><Link href="/sign-up">{t("signUp")}</Link></Button>
        </div>
      </header>

      <main className="px-5 sm:px-8">
        <section className="mx-auto max-w-5xl pb-16 pt-14 text-center md:pb-24 md:pt-20">
          <Badge variant="secondary">{t("badge", { version })}</Badge>
          <h1 className="mx-auto mt-5 max-w-3xl font-display text-4xl font-bold leading-[1.05] tracking-[-0.03em] text-balance sm:text-6xl [&:lang(zh)]:tracking-normal">{t("title")}</h1>
          <p className="mx-auto mt-5 max-w-xl text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{t("body")}</p>
          <div className="mt-8 flex flex-col items-center gap-3">
            {yours ? (
              <>
                <DownloadLink system={yours} version={version} main><DownloadIcon className="size-4" />{t("downloadFor", { system: t(`systems.${yours}.name`) })}</DownloadLink>
                <p className="text-sm text-muted-foreground">{t(`systems.${yours}.needs`)}</p>
              </>
            ) : onIphone ? (
              <Button asChild size="lg" className="h-12 rounded-full px-7"><a href={APP_STORE_URL}>{t("phone.cta")}</a></Button>
            ) : (
              <p className="text-sm text-muted-foreground">{t("onComputer")}</p>
            )}
          </div>
          <DesktopAppPicture alt={t("pictureAlt")} priority className="mt-12" />
        </section>

        <section aria-labelledby="files" className="mx-auto max-w-4xl">
          <h2 id="files" className="font-display text-3xl font-bold tracking-tight">{t("filesTitle")}</h2>
          <ul className="mt-6 divide-y border-y">
            {DESKTOP_SYSTEMS.map((system) => (
              <li key={system} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-5">
                <div>
                  <h3 className="font-semibold">{t(`systems.${system}.name`)}</h3>
                  <p className="mt-0.5 text-sm text-muted-foreground">{t(`systems.${system}.needs`)}</p>
                </div>
                <DownloadLink system={system} version={version}><DownloadIcon className="size-4" /><span aria-hidden>{t("download")}</span><span className="sr-only">{t("downloadFor", { system: t(`systems.${system}.name`) })}</span></DownloadLink>
              </li>
            ))}
            <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-5">
              <div>
                <h3 className="font-semibold">iPhone</h3>
                <p className="mt-0.5 text-sm text-muted-foreground">{t("phone.body")}</p>
              </div>
              <Button asChild variant="outline" className="rounded-full"><a href={APP_STORE_URL} target="_blank" rel="noopener noreferrer">{t("phone.cta")}</a></Button>
            </li>
          </ul>
        </section>

        <section aria-labelledby="first-start" className="mx-auto max-w-4xl py-16 md:py-24">
          <h2 id="first-start" className="font-display text-3xl font-bold tracking-tight">{t("firstStart.title")}</h2>
          <p className="mt-3 max-w-2xl leading-relaxed text-muted-foreground">{t("firstStart.body")}</p>
          <div className="mt-8 grid gap-x-10 gap-y-10 md:grid-cols-3">
            {DESKTOP_SYSTEMS.map((system) => (
              <div key={system} className="min-w-0">
                <h3 className="font-semibold">{t(`systems.${system}.name`)}</h3>
                <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm leading-relaxed text-muted-foreground marker:text-foreground">
                  {STEPS.map((step) => (
                    <li key={step}>
                      {t(`firstStart.${system}.${step}`)}
                      {system === "linux" && step === "2" && <pre className="mt-2 overflow-x-auto rounded-lg border bg-canvas p-3 font-mono text-xs leading-6 text-foreground">{INSTALL_ON_LINUX}</pre>}
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </div>
        </section>

        <section aria-labelledby="alpha" className="mx-auto max-w-4xl pb-16 md:pb-24">
          <h2 id="alpha" className="font-display text-3xl font-bold tracking-tight">{t("alpha.title")}</h2>
          <ul className="mt-5 max-w-2xl space-y-3 leading-relaxed text-muted-foreground">
            <li>{t("alpha.web")}</li>
            <li>{t("alpha.updates")}</li>
            <li>{t("alpha.server")}</li>
            <li>{t.rich("alpha.source", { link: (text) => <a href={DESKTOP_SOURCE_URL} target="_blank" rel="noopener noreferrer" className={LINK}>{text}</a> })}</li>
          </ul>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}
