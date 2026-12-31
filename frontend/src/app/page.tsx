import type { Metadata } from "next";
import { cookies } from "next/headers";
import { getTranslations } from "next-intl/server";

import { HomeRouter } from "@/components/home-router";
import { IntlScope } from "@/components/intl-scope";
import { assignLanding, LANDING_COOKIE } from "@/lib/landing-experiment";
import { getLandingFaqs } from "@/lib/landing-faq";
import { APP_STORE_URL, COMPANY_NAME, COMPANY_PHONE, getSiteUrl } from "@/lib/site";
import { pageAlternates } from "@/lib/seo";

const siteUrl = getSiteUrl();

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("marketing");
  const title = t("metadata.title");

  return {
    title: {
      absolute: title,
    },
    description: t("metadata.description"),
    alternates: pageAlternates("/"),
    keywords: [
      t("metadata.keywords.clipper"),
      t("metadata.keywords.openSource"),
      t("metadata.keywords.shorts"),
      t("metadata.keywords.longToShorts"),
      t("metadata.keywords.maker"),
    ],
    openGraph: {
      title,
      description: t("metadata.openGraphDescription"),
      url: siteUrl,
      siteName: "SupoClip",
      type: "website",
    },
    twitter: {
      card: "summary_large_image",
      title,
      description: t("metadata.twitterDescription"),
    },
  };
}

export default async function HomePage({ searchParams }: { searchParams: Promise<{ landing?: string | string[] }> }) {
  const landing = assignLanding({
    split: process.env.LANDING_EXPERIMENT,
    cookie: (await cookies()).get(LANDING_COOKIE)?.value,
    preview: (await searchParams).landing,
  });
  const t = await getTranslations("marketing");
  const structuredData = [
    {
      "@context": "https://schema.org",
      "@type": "Organization",
      name: "SupoClip",
      legalName: COMPANY_NAME,
      url: siteUrl,
      logo: `${siteUrl}/logo.png`,
      telephone: COMPANY_PHONE,
      address: {
        "@type": "PostalAddress",
        streetAddress: "8 The Green, Suite B",
        addressLocality: "Dover",
        addressRegion: "DE",
        postalCode: "19901",
        addressCountry: "US",
      },
      sameAs: ["https://github.com/FujiwaraChoki/supoclip", APP_STORE_URL],
    },
    {
      "@context": "https://schema.org",
      "@type": "SoftwareApplication",
      name: "SupoClip",
      applicationCategory: "MultimediaApplication",
      operatingSystem: "Web, macOS, Windows, Linux, iOS, Docker",
      url: siteUrl,
      description: t("metadata.structured.software"),
      featureList: [
        t("metadata.structured.featureDiscovery"),
        t("metadata.structured.featureCrop"),
        t("metadata.structured.featureCaptions"),
        t("metadata.structured.featureExports"),
        t("metadata.structured.featureSelfHost"),
      ],
      offers: {
        "@type": "Offer",
        price: "0",
        priceCurrency: "USD",
        category: t("metadata.structured.offerCategory"),
      },
    },
    {
      "@context": "https://schema.org",
      "@type": "MobileApplication",
      name: "SupoClip",
      applicationCategory: "MultimediaApplication",
      operatingSystem: "iOS",
      url: APP_STORE_URL,
      installUrl: APP_STORE_URL,
      description: t("metadata.structured.ios"),
      offers: {
        "@type": "Offer",
        price: "0",
        priceCurrency: "USD",
      },
    },
    {
      "@context": "https://schema.org",
      "@type": "WebSite",
      name: "SupoClip",
      url: siteUrl,
      description: t("metadata.structured.website"),
    },
    {
      "@context": "https://schema.org",
      "@type": "FAQPage",
      mainEntity: getLandingFaqs(t).map((faq) => ({
        "@type": "Question",
        name: faq.question,
        acceptedAnswer: { "@type": "Answer", text: faq.answer },
      })),
    },
  ];

  return (
    <>
      {structuredData.map((entry) => (
        <script
          key={entry["@type"]}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(entry) }}
        />
      ))}
      {/* The footage page has the sign-up form on it. */}
      <IntlScope namespaces={landing.variant === "footage" ? ["marketing", "editor", "agent", "auth"] : ["marketing", "editor", "agent"]}>
        <HomeRouter landing={landing} />
      </IntlScope>
    </>
  );
}
