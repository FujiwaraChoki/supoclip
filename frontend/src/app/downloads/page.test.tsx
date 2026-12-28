import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import downloads from "../../../messages/en/downloads.json";
import { desktopDownloadUrl, FALLBACK_VERSION } from "@/lib/desktop-app";
import DownloadsPage from "./page";

const request = vi.hoisted(() => ({ userAgent: "" }));
const track = vi.hoisted(() => vi.fn());

vi.mock("next/headers", () => ({ headers: async () => new Headers({ "user-agent": request.userAgent }) }));
vi.mock("next-intl/server", () => ({
  getTranslations: async () => createTranslator({ locale: "en", messages: { downloads }, namespace: "downloads" }),
}));
vi.mock("@/components/marketing/site-footer", () => ({ SiteFooter: () => <footer /> }));
vi.mock("@/lib/analytics", () => ({ trackEvent: track }));

beforeEach(() => {
  track.mockReset();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
});
afterEach(() => vi.unstubAllGlobals());

it("offers the visitor's own system first and every other one below", async () => {
  request.userAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)";
  render(await DownloadsPage());
  const own = screen.getAllByRole("link", { name: "Download for Windows" });
  expect(own).toHaveLength(2);
  expect(own[0]).toHaveAttribute("href", desktopDownloadUrl("windows", FALLBACK_VERSION));
  expect(screen.getByRole("link", { name: "Download for Mac" })).toHaveAttribute("href", desktopDownloadUrl("mac", FALLBACK_VERSION));
  expect(screen.getByRole("link", { name: "Download for Linux" })).toHaveAttribute("href", desktopDownloadUrl("linux", FALLBACK_VERSION));

  own[0].addEventListener("click", (event) => event.preventDefault());
  own[0].click();
  expect(track).toHaveBeenCalledWith("desktop_download_clicked", expect.objectContaining({ system: "windows" }));
});

it("sends an iPhone to the App Store instead", async () => {
  request.userAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Mobile/15E148";
  render(await DownloadsPage());
  expect(screen.getAllByRole("link", { name: downloads.phone.cta })).toHaveLength(2);
  expect(screen.getAllByRole("link", { name: "Download for Mac" })).toHaveLength(1);
});
