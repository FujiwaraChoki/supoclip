import { resolveSitemap } from "next/dist/build/webpack/loaders/metadata/resolve-route-data";
import { afterEach, expect, it, vi } from "vitest";

import { blogPosts, getBlogPostMetadata } from "@/lib/blog-posts";
import { marketingLinks } from "@/lib/marketing-links";
import { getSiteUrl } from "@/lib/site";
import fixture from "@/test/fixtures/examples-manifest.json";
import { metadata as inviteMetadata } from "./invite/layout";
import sitemap from "./sitemap";

afterEach(() => vi.unstubAllGlobals());

it("keeps video text and query strings intact in the serialized sitemap", async () => {
  const manifest = structuredClone(fixture);
  const clip = manifest.videos[0].clips[0];
  clip.title = "Questions & answers <part one>";
  clip.video_url += "?format=mp4&preview=true";
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(manifest)));

  const xml = new DOMParser().parseFromString(resolveSitemap(await sitemap()), "application/xml");
  expect(xml.querySelector("parsererror")).toBeNull();
  const values = (name: string) => Array.from(xml.getElementsByTagName(name), (element) => element.textContent);
  expect(values("video:title")).toContain(clip.title);
  expect(values("video:content_loc")).toContain(clip.video_url);
  const urls = values("loc");
  expect(new Set(urls).size).toBe(urls.length);
  for (const { href } of marketingLinks) {
    expect(urls).toContain(getSiteUrl() + href);
  }
  for (const post of blogPosts) {
    expect(urls).toContain(getBlogPostMetadata(post).alternates?.canonical);
  }
});

it("supplies social cards for posts with and without editorial artwork", () => {
  for (const post of blogPosts) {
    const metadata = getBlogPostMetadata(post);
    const url = post.image?.src ?? "/opengraph-image";
    expect(metadata.openGraph?.images).toMatchObject([{ url }]);
    expect(metadata.twitter?.images).toMatchObject([{ url }]);
  }
});

it("keeps tokenized invitations out of search results", () => {
  expect(inviteMetadata.robots).toMatchObject({ index: false, follow: false });
});
