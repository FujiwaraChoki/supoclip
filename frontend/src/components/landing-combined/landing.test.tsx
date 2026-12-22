import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";

import common from "../../../messages/en/common.json";
import billing from "../../../messages/en/billing.json";
import editor from "../../../messages/en/editor.json";
import marketing from "../../../messages/en/marketing.json";
import { TooltipProvider } from "@/components/ui/tooltip";
import CombinedLanding from "./landing";

vi.mock("@/components/marketing/creator-offer-banner", () => ({ CreatorOfferBanner: () => null }));
vi.mock("@/components/marketing/site-footer", () => ({ SiteFooter: () => <footer /> }));

const copy = marketing.combined;
const show = () =>
  render(
    <NextIntlClientProvider locale="en" messages={{ common, billing, editor, marketing }}>
      <TooltipProvider><CombinedLanding /></TooltipProvider>
    </NextIntlClientProvider>,
  );

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("opens with the offer and a link field, and repeats the field at the end", () => {
  show();
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(copy.hero.title.replace(/<\/?mark>/g, ""));
  expect(screen.getAllByRole("button", { name: copy.hero.cta })).toHaveLength(2);
  expect(screen.getByRole("link", { name: copy.hero.upload })).toHaveAttribute("href", "/sign-up");
  expect(screen.getByText("99,000+")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Pro" })).toBeInTheDocument();
});

it("walks through the demo by itself until someone picks a tab", () => {
  vi.useFakeTimers();
  show();
  const tab = (id: keyof typeof copy.demo.tabs) => screen.getByRole("tab", { name: copy.demo.tabs[id].name });
  expect(tab("clips")).toHaveAttribute("aria-selected", "true");
  act(() => { vi.advanceTimersByTime(6000); });
  expect(tab("captions")).toHaveAttribute("aria-selected", "true");
  fireEvent.click(tab("effects"));
  act(() => { vi.advanceTimersByTime(30_000); });
  expect(tab("effects")).toHaveAttribute("aria-selected", "true");
  const subtle = within(screen.getByRole("tabpanel")).getByRole("button", { name: copy.demo.effects.subtle });
  fireEvent.click(subtle);
  expect(subtle).toHaveAttribute("aria-pressed", "true");
});

it("keeps a pasted link for after sign-up, and ignores one that is no link", () => {
  show();
  const field = screen.getAllByRole("textbox", { name: copy.hero.linkLabel })[0];
  const form = field.closest("form")!;
  form.addEventListener("submit", (event) => event.preventDefault());
  fireEvent.change(field, { target: { value: "not a link" } });
  fireEvent.submit(form);
  expect(localStorage).toHaveLength(0);
  fireEvent.change(field, { target: { value: "youtu.be/abc123" } });
  fireEvent.submit(form);
  expect(JSON.stringify({ ...localStorage })).toContain("https://youtu.be/abc123");
  expect(form.querySelector<HTMLInputElement>("input[name=next]")?.value).toBe("/?resume=generation");
});

it("plays one clip with sound at a time", () => {
  show();
  const clips = screen.getAllByRole("button", { name: copy.finished.sound });
  expect(clips).toHaveLength(4);
  fireEvent.click(clips[0]);
  fireEvent.click(clips[2]);
  expect(screen.getAllByRole("button", { name: copy.finished.mute })).toEqual([clips[2]]);
  fireEvent.click(clips[2]);
  expect(screen.queryByRole("button", { name: copy.finished.mute })).toBeNull();
});

it("shows what each plan includes on request", () => {
  show();
  const feature = screen.getAllByText(marketing.pricing.hosted.tracking)[0];
  expect(feature).not.toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: copy.pricing.showAll }));
  expect(feature).toBeVisible();
});
