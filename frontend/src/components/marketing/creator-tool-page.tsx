import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";

import { IntlScope } from "@/components/intl-scope";
import { RelatedGuides } from "@/components/marketing/related-guides";
import { SiteFooter } from "@/components/marketing/site-footer";
import { pageAlternates } from "@/lib/seo";
import { getSiteUrl } from "@/lib/site";

export function toolMetadata(path: string, title: string, description: string): Metadata {
  const url = getSiteUrl() + path;
  return {
    title: { absolute: title + " | SupoClip" },
    description,
    alternates: pageAlternates(path),
    openGraph: { title, description, url, siteName: "SupoClip", type: "website" },
    twitter: { title, description, card: "summary_large_image" },
  };
}

export function CreatorToolPage({ path, children }: { path: string; children: React.ReactNode }) {
  return (
    <IntlScope namespaces={["marketing"]}>
      <div lang="en" className="bg-background text-foreground">
        <header className="border-b">
          <nav aria-label="Main" className="mx-auto flex max-w-6xl items-center gap-5 px-5 py-5 text-sm font-medium">
            <Link href="/" className="mr-auto flex items-center gap-2 text-xl font-bold">
              <Image src="/logo.png" alt="" width={28} height={28} className="rounded-lg dark:invert" />SupoClip
            </Link>
            <Link href="/blog">Guides</Link>
            <Link href="/sign-up" className="rounded-full bg-primary px-4 py-2 text-primary-foreground">Sign up</Link>
          </nav>
        </header>
        <main className="mx-auto max-w-6xl space-y-14 px-5 py-10 md:space-y-20 md:py-16">
          {children}
          <RelatedGuides href={path} />
        </main>
      </div>
      <SiteFooter />
    </IntlScope>
  );
}
