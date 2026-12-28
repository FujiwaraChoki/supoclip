import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import ListPage from "./page";

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({ data: { user: { id: "user-1" } }, isPending: false }),
}));

const tasks = [
  {
    id: "old-cut",
    user_id: "user-1",
    source_id: "source-old",
    source_title: "Podcast",
    source_type: "youtube",
    source_url: "https://youtu.be/dQw4w9WgXcQ",
    status: "completed",
    clips_count: 3,
    created_at: "2026-10-01T00:00:00Z",
    updated_at: "2026-10-01T00:00:00Z",
  },
  {
    id: "standup",
    user_id: "user-1",
    source_id: "source-standup",
    source_title: "Weekly standup",
    source_type: "youtube",
    source_url: "https://www.youtube.com/watch?v=abcdefghijk",
    status: "completed",
    clips_count: 1,
    created_at: "2026-10-03T00:00:00Z",
    updated_at: "2026-10-03T00:00:00Z",
  },
  {
    id: "new-cut",
    user_id: "user-1",
    source_id: "source-new",
    source_title: "Podcast (recut)",
    source_type: "youtube",
    source_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    status: "completed",
    clips_count: 4,
    created_at: "2026-10-04T00:00:00Z",
    updated_at: "2026-10-04T00:00:00Z",
  },
];

afterEach(() => vi.unstubAllGlobals());

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ tasks })));
});

it("groups repeat runs of the same original video", async () => {
  render(<ListPage />);

  expect(await screen.findByRole("link", { name: /Podcast \(recut\)/ })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { level: 2, name: "Podcast (recut)" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("tab", { name: "By video" }));

  const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
  expect(headings).toEqual(["Podcast", "Weekly standup"]);
  expect(screen.queryByText("2 generations")).not.toBeInTheDocument();

  const links = screen.getAllByRole("link")
    .map((link) => link.getAttribute("href"))
    .filter((href) => href?.startsWith("/tasks/"));
  expect(links).toEqual(["/tasks/new-cut", "/tasks/old-cut", "/tasks/standup"]);
});

it("shows an error when the first load fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
  render(<ListPage />);

  expect(await screen.findByText("Failed to fetch tasks: 500")).toBeInTheDocument();
});

it("polls while a generation is processing and keeps the list when a refresh fails", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const processing = [{ ...tasks[0], status: "processing" }];
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ tasks: processing }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValue(Response.json({ tasks: [tasks[0]] }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ListPage />);

    expect(await screen.findByRole("link", { name: /Podcast/ })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("link", { name: /Podcast/ })).toBeInTheDocument();
    expect(screen.queryByText(/Failed to fetch tasks/)).not.toBeInTheDocument();

    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock).toHaveBeenCalledTimes(3);

    // Nothing is processing any more, so polling stops.
    await vi.advanceTimersByTimeAsync(15000);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  } finally {
    vi.useRealTimers();
  }
});

it("loads older generations past the first page with Load more", async () => {
  const [oldest, middle, newest] = tasks;
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const offset = new URL(String(input), "http://localhost").searchParams.get("offset");
    return Promise.resolve(offset === "2"
      ? Response.json({ tasks: [oldest], total: 1, total_count: 3, offset: 2, has_more: false, next_offset: null })
      : Response.json({ tasks: [newest, middle], total: 2, total_count: 3, offset: 0, has_more: true, next_offset: 2 }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<ListPage />);

  expect(await screen.findByRole("link", { name: /Podcast \(recut\)/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /^Podcast\b(?! \()/ })).not.toBeInTheDocument();
  expect(screen.getByText("Showing 2 of 3")).toBeInTheDocument();
  expect(screen.getByText(/^3 generations/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Load more" }));

  expect(await screen.findByText("Showing 3 of 3")).toBeInTheDocument();
  const links = screen.getAllByRole("link")
    .map((link) => link.getAttribute("href"))
    .filter((href) => href?.startsWith("/tasks/"));
  expect(links).toEqual(["/tasks/new-cut", "/tasks/standup", "/tasks/old-cut"]);
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain("offset=2");
});

it("hides Load more when the whole library fits on one page", async () => {
  render(<ListPage />);

  expect(await screen.findByRole("link", { name: /Podcast \(recut\)/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  expect(screen.queryByText(/^Showing/)).not.toBeInTheDocument();
});

it("handles tasks with missing source_title without crashing the library", async () => {
  const mixed = [
    { ...tasks[0], id: "deleted-src", source_title: null },
    tasks[1],
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ tasks: mixed })));
  render(<ListPage />);

  expect(await screen.findByRole("link", { name: /Weekly standup/ })).toBeInTheDocument();
  fireEvent.change(screen.getByPlaceholderText("Search by title"), { target: { value: "standup" } });
  expect(screen.getByRole("link", { name: /Weekly standup/ })).toBeInTheDocument();
  expect(screen.queryAllByRole("link").filter((el) => el.getAttribute("href") === "/tasks/deleted-src")).toHaveLength(0);
});

async function renderLargeLibrary(observer?: new (callback: IntersectionObserverCallback) => unknown) {
  const manyTasks = Array.from({ length: 60 }, (_, i) => ({
    ...tasks[0],
    id: `proj-${i + 1}`,
    source_id: `src-${i + 1}`,
    source_title: `Episode ${i + 1}`,
  }));
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(Response.json({ tasks: manyTasks }))));
  vi.stubGlobal("IntersectionObserver", observer);
  render(<ListPage />);
  expect(await screen.findByRole("link", { name: /Episode 1\b/ })).toBeInTheDocument();
}

function projectLinks() {
  return screen.getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/tasks/proj-"));
}

it("shows every loaded project without IntersectionObserver", async () => {
  await renderLargeLibrary();
  expect(projectLinks()).toHaveLength(60);
});

it("expands the project list on successive intersections", async () => {
  let intersect: () => void;
  class MockObserver {
    constructor(callback: IntersectionObserverCallback) {
      intersect = () => callback([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  await renderLargeLibrary(MockObserver);
  expect(projectLinks()).toHaveLength(25);
  for (const count of [50, 60]) {
    act(() => intersect());
    expect(projectLinks()).toHaveLength(count);
  }
});

it("offers only the filters and batch actions that would do something", async () => {
  render(<ListPage />, { wrapper: TooltipProvider });
  await screen.findByRole("link", { name: /Podcast \(recut\)/ });
  // Everything is ready, so there is nothing to filter.
  expect(screen.queryByRole("tablist", { name: "Filter generations" })).not.toBeInTheDocument();
  expect(screen.queryByText("Completed")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("checkbox", { name: "Select Podcast (recut)" }));
  expect(screen.getByRole("button", { name: "Delete" })).toBeEnabled();
  expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();
});

it("offers status filters and retry once a generation has failed", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ tasks: [{ ...tasks[0], status: "error" }, tasks[1]] })));
  render(<ListPage />, { wrapper: TooltipProvider });
  await screen.findByRole("link", { name: /Podcast/ });
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["All", "Ready1", "Needs attention1", "Newest", "By video"]);

  fireEvent.click(screen.getByRole("checkbox", { name: "Select Podcast" }));
  expect(screen.getByRole("button", { name: /Retry/ })).toBeEnabled();
});
