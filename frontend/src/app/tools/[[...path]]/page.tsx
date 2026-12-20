import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowUpRight, Calculator, Captions, ListMusic, Table2 } from "lucide-react";
import { SiteFooter } from "@/components/marketing/site-footer";
import { freeTools } from "@/lib/free-tools";
import { getSiteUrl } from "@/lib/site";
import { Pricing } from "../pricing";
import { TranscriptTool } from "../transcript-tool";

const directory = {
  slug: "",
  title: "Free tools for video creators",
  description: "Plan your clipping budget, time captions and pick podcast highlights. No sign-up required.",
};
const icons = [Calculator, Table2, Captions, ListMusic];
type Props = { params: Promise<{ path?: string[] }> };

async function lookup({ params }: Props) {
  const { path } = await params;
  if (!path) return directory;
  return freeTools.find(({ slug }) => slug === path.join("/")) ?? notFound();
}

export async function generateMetadata(props: Props): Promise<Metadata> {
  const { title, description, slug } = await lookup(props);
  const url = `${getSiteUrl()}/tools${slug ? `/${slug}` : ""}`;
  return { title, description, alternates: { canonical: url }, openGraph: { title, description, url } };
}

export default async function ToolsPage(props: Props) {
  const { title, description, slug } = await lookup(props);
  return (
    <>
      <main lang="en" className="mx-auto max-w-4xl px-5 py-10 md:py-16">
        <nav aria-label="Breadcrumb" className="mb-12 flex gap-3 text-sm">
          <Link className="font-bold" href="/">SupoClip</Link> / <Link href="/tools">Free tools</Link>
        </nav>
        <h1 className="text-balance text-4xl font-semibold tracking-tight md:text-5xl">{title}</h1>
        <p className="mt-4 mb-8 max-w-2xl text-lg text-muted-foreground">{description}</p>
        {slug === "opusclip-vs-supoclip-cost-calculator" && <Pricing calculator />}
        {slug === "clipping-software-price-comparison" && <Pricing />}
        {slug === "video-caption-generator" && <TranscriptTool key={slug} captions />}
        {slug === "podcast-clip-timestamp-finder" && <TranscriptTool key={slug} />}
        {slug && <h2 className="mt-12 mb-4 text-xl font-semibold">More free tools</h2>}
        <div className="grid gap-4 sm:grid-cols-2">
          {freeTools.map((tool, index) => {
            const Icon = icons[index];
            return tool.slug !== slug && (
              <Link key={tool.slug} href={`/tools/${tool.slug}`} className="rounded-2xl border p-6 transition-colors hover:bg-muted">
                <div className="mb-6 flex justify-between"><Icon aria-hidden /><ArrowUpRight aria-hidden size={18} /></div>
                <h3 className="text-lg font-semibold">{tool.title}</h3>
                <p className="mt-2 text-sm text-muted-foreground">{tool.description}</p>
              </Link>
            );
          })}
        </div>
        <Link href="/sign-up" className="mt-8 inline-block underline">Create clips automatically with SupoClip →</Link>
      </main>
      <SiteFooter />
    </>
  );
}
