import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";

import auth from "../../../messages/en/auth.json";
import billing from "../../../messages/en/billing.json";
import common from "../../../messages/en/common.json";
import editor from "../../../messages/en/editor.json";
import marketing from "../../../messages/en/marketing.json";
import { TooltipProvider } from "@/components/ui/tooltip";
import { signUp } from "@/lib/auth-client";
import { ANATOMY, clock, EPISODES } from "./episodes";
import FootageLanding from "./landing";
import { videoLink } from "./link-form";

vi.mock("@/components/marketing/creator-offer-banner", () => ({ CreatorOfferBanner: () => null }));
vi.mock("@/components/marketing/site-footer", () => ({ SiteFooter: () => <footer /> }));
vi.mock("@/lib/auth-client", () => ({ signUp: { email: vi.fn() }, useSession: () => ({ data: null, isPending: false }) }));

const copy = marketing.footage;
const pending = () => localStorage.getItem("supoclip:pending-generation");
let onIntersect: ((entries: { target: Element; isIntersecting: boolean }[]) => void)[] = [];

function start(link: string) {
  render(
    <NextIntlClientProvider locale="en" messages={{ auth, billing, common, editor, marketing }}>
      <TooltipProvider><FootageLanding /></TooltipProvider>
    </NextIntlClientProvider>,
  );
  const field = screen.getAllByRole("textbox", { name: copy.hero.linkLabel })[0];
  fireEvent.change(field, { target: { value: link } });
  fireEvent.submit(field.closest("form")!);
  return within(screen.getByRole("dialog"));
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(signUp.email).mockReset();
  onIntersect = [];
  // jsdom has no media playback and no canvas.
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockReturnValue();
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: (typeof onIntersect)[number]) { onIntersect.push(callback); }
    observe() {} unobserve() {} disconnect() {}
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("only takes links SupoClip can clip", () => {
  expect(videoLink(" youtu.be/OpANpfEjNw8 ")).toBe("https://youtu.be/OpANpfEjNw8");
  for (const value of ["", "hello", "https://example.com/video"]) expect(videoLink(value)).toBeNull();
});

it("signs up on the page and keeps the pasted video for afterwards", async () => {
  vi.mocked(signUp.email).mockResolvedValue({ data: { token: null }, error: null } as never);
  const dialog = start("youtu.be/OpANpfEjNw8");
  expect(dialog.getByRole("heading", { name: copy.start.titleVideo })).toBeInTheDocument();
  expect(dialog.getByText("Your YouTube video")).toBeInTheDocument();
  expect(pending()).toContain("https://youtu.be/OpANpfEjNw8");
  expect(dialog.getByRole("link", { name: auth.signUpPage.signIn })).toHaveAttribute("href", "/sign-in?next=%2F%3Fresume%3Dgeneration");

  for (const [name, value] of [["name", "Jane"], ["email", "jane@example.com"], ["password", "Password123!"]] as const) {
    fireEvent.change(dialog.getByPlaceholderText(auth.signUp[name]), { target: { value } });
  }
  fireEvent.click(dialog.getByRole("button", { name: auth.signUp.submit }));
  expect(await dialog.findByText(auth.signUp.verifyTitle)).toBeInTheDocument();
  expect(signUp.email).toHaveBeenCalledWith(expect.objectContaining({ callbackURL: "/?resume=generation" }));
  expect(dialog.queryByText("Your YouTube video")).toBeNull();
});

it("still opens sign-up without a usable link, and keeps nothing", () => {
  const dialog = start("not a link");
  expect(dialog.getByRole("heading", { name: copy.start.title })).toBeInTheDocument();
  expect(pending()).toBeNull();
});

it("keeps the button at hand on phones only while no link field is on screen", () => {
  start("");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const bar = [...document.querySelectorAll("[inert]")].find((element) => element.textContent === copy.hero.cta)!;
  const form = document.querySelector("[data-link-form]")!;
  const report = (isIntersecting: boolean) => act(() => onIntersect.forEach((callback) => callback([{ target: form, isIntersecting }])));
  report(true);
  expect(bar).toHaveAttribute("inert");
  report(false);
  expect(bar).not.toHaveAttribute("inert");
});

it("cuts the episode into clips, and stays on the one somebody picks", () => {
  vi.useFakeTimers();
  start("");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const phase = () => document.querySelector("[data-phase]")!.getAttribute("data-phase");
  const picked = () => within(screen.getByRole("group", { name: copy.stage.pick })).getAllByRole("button").findIndex((button) => button.getAttribute("aria-pressed") === "true");
  const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms));
  act(() => onIntersect.forEach((callback) => callback([{ target: document.body, isIntersecting: true }])));
  expect(phase()).toBe("whole");
  wait(1700);
  expect(phase()).toBe("cutting");
  wait(750);
  expect(phase()).toBe("clips");
  wait(9000);
  expect([picked(), phase()]).toEqual([1, "whole"]);

  fireEvent.click(screen.getByRole("button", { name: new RegExp(EPISODES.at(-1)!.name) }));
  wait(1700);
  wait(750);
  wait(60_000);
  expect([picked(), phase()]).toEqual([EPISODES.length - 1, "clips"]);
  vi.useRealTimers();
});

it("jumps to an edit in the finished clip", () => {
  start("");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const edit = ANATOMY.edits.find(({ from }) => from > 0)!;
  const name = copy.anatomy.jump.replace("{edit}", copy.anatomy.kinds[edit.kind]).replace("{time}", clock(edit.from));
  fireEvent.click(screen.getAllByRole("button", { name })[0]);
  expect((screen.getByLabelText(ANATOMY.clip.title, { selector: "video" }) as HTMLVideoElement).currentTime).toBe(edit.from);
});

it("goes through what one episode can become until somebody picks", () => {
  vi.useFakeTimers();
  start("");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const kinds = () => within(screen.getByRole("group", { name: copy.make.pick })).getAllByRole("button");
  const picked = () => kinds().findIndex((button) => button.getAttribute("aria-pressed") === "true");
  act(() => onIntersect.forEach((callback) => callback([{ target: document.body, isIntersecting: true }])));
  expect(picked()).toBe(0);
  act(() => vi.advanceTimersByTime(5500));
  expect(picked()).toBe(1);

  fireEvent.click(kinds()[4]);
  act(() => vi.advanceTimersByTime(30_000));
  expect(picked()).toBe(4);
  vi.useRealTimers();
});

it("moves the logo on every clip at once, also with the keyboard", () => {
  start("");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const logos = () => screen.getAllByText(copy.look.logo).map((logo) => logo.style.left);
  const before = logos();
  expect(new Set(before).size).toBe(1);
  fireEvent.keyDown(screen.getByRole("button", { name: copy.look.drag }), { key: "ArrowLeft" });
  expect(logos()).toHaveLength(4);
  expect(new Set(logos()).size).toBe(1);
  expect(parseFloat(logos()[0])).toBeLessThan(parseFloat(before[0]));
});
