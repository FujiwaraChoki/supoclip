import { render, screen, waitFor } from "@testing-library/react";

const { session, home, router, trackEvent } = vi.hoisted(() => ({
  router: { replace: vi.fn() },
  session: { value: { data: null as unknown, isPending: false } },
  home: { agent: undefined as unknown, onboarding: undefined as unknown, params: "" },
  trackEvent: vi.fn(),
}));
vi.mock("@/lib/auth-client", () => ({ useSession: () => session.value }));
vi.mock("@/lib/analytics", () => ({ trackEvent }));
vi.mock("@/hooks/use-agent-status", () => ({ useAgentStatus: () => home.agent }));
vi.mock("@/hooks/use-onboarding-status", () => ({ useOnboardingStatus: () => home.onboarding }));
vi.mock("@/components/onboarding/pebble-flow", () => ({ usePebbleFlow: () => [{}, () => {}] }));
vi.mock("@tanstack/react-query", () => ({ useQueryClient: () => ({}) }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(home.params), useRouter: () => router }));
vi.mock("@/components/landing-page", () => ({ default: () => <p>control page</p> }));
vi.mock("@/components/landing-combined/landing", () => ({ default: () => <p>combined page</p> }));
vi.mock("@/components/landing-footage/landing", () => ({ default: () => <p>footage page</p> }));
vi.mock("@/components/home-app", () => ({ default: ({ agentMoved }: { agentMoved?: boolean }) => <p>create form{agentMoved ? ", agent moved" : ""}</p> }));

import { HomeRouter } from "./home-router";

beforeEach(() => {
  trackEvent.mockClear();
  router.replace.mockClear();
  session.value = { data: null, isPending: false };
  Object.assign(home, { agent: undefined, onboarding: undefined, params: "" });
  document.cookie = "supoclip_landing_2=; max-age=0; path=/";
});

it("shows today's page and counts nothing without a test", async () => {
  render(<HomeRouter />);
  expect(await screen.findByText("control page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
  expect(document.cookie).not.toContain("supoclip_landing_2");
});

it.each(["control", "combined", "footage"] as const)("shows %s, counts it once and remembers it", async (variant) => {
  const landing = { variant, counted: true };
  const { rerender } = render(<HomeRouter landing={landing} />);
  expect(await screen.findByText(`${variant} page`)).toBeInTheDocument();
  rerender(<HomeRouter landing={{ ...landing }} />);
  expect(trackEvent.mock.calls).toEqual([["landing_viewed", { variant, "$feature/landing-page-2": variant }]]);
  expect(document.cookie).toContain(`supoclip_landing_2=${variant}`);
});

it("does not count previews", async () => {
  render(<HomeRouter landing={{ variant: "combined", counted: false }} />);
  expect(await screen.findByText("combined page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
});

it("waits for the session, and never counts someone who is signed in", async () => {
  const landing = { variant: "combined", counted: true } as const;
  session.value = { data: null, isPending: true };
  const { rerender } = render(<HomeRouter landing={landing} />);
  expect(await screen.findByText("combined page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
  session.value = { data: { user: { id: "user-1" } }, isPending: false };
  rerender(<HomeRouter landing={landing} />);
  await waitFor(() => expect(screen.queryByText("combined page")).not.toBeInTheDocument());
  expect(trackEvent).not.toHaveBeenCalled();
});

describe("signed in", () => {
  const agent = { available: true, reason: null, has_chats: true, chat_move: null };
  const show = (state: Partial<typeof home>) => {
    session.value = { data: { user: { id: "user-1" } }, isPending: false };
    Object.assign(home, { onboarding: null, agent, ...state });
    render(<HomeRouter />);
  };

  it("opens the create form for everyone, without waiting for the agent", async () => {
    show({ agent: undefined });
    expect(await screen.findByText("create form")).toBeInTheDocument();
  });

  it.each([
    ["new", "create form"], // The notice is still telling them.
    ["seen", "create form, agent moved"],
    [null, "create form"],
  ])("keeps pointing to Chat until it has been opened (%s)", async (chat_move, expected) => {
    show({ agent: { ...agent, chat_move } });
    expect(await screen.findByText(expected)).toBeInTheDocument();
  });

  it("sends old links to the agent's home screen to Chat", async () => {
    show({ params: "mode=agent" });
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/agent"));
    expect(screen.queryByText(/create form/)).toBeNull();
  });

  it.each([
    ["mode=agent", { available: false, reason: "plan", has_chats: false }],
    ["mode=agent", null],
    ["mode=manual", agent],
    ["resume=generation", agent],
  ])("stays on the form for ?%s with %j", async (params, status) => {
    show({ params, agent: status });
    expect(await screen.findByText("create form")).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });
});
