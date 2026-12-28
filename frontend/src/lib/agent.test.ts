import { answeredReply, chatVisible, firstLink, type AgentItem, type AgentStatus } from "./agent";

describe("agent helpers", () => {
  it.each([
    [undefined, false],
    [null, false],
    [{ available: true, reason: null, has_chats: false }, true],
    // Free, never used it: no locked tab in the way.
    [{ available: false, reason: "plan", has_chats: false }, false],
    // The plan ended or the free messages are used: their chats stay readable.
    [{ available: false, reason: "plan", has_chats: true }, true],
    [{ available: false, reason: "trial_used", has_chats: false }, true],
    // Switched off, or not set up on this server.
    [{ available: false, reason: "disabled", has_chats: true }, false],
    [{ available: false, reason: "not_configured", has_chats: true }, false],
  ])("shows Chat in the navigation for %j: %s", (status, shown) => {
    expect(chatVisible(status as AgentStatus | null | undefined)).toBe(shown);
  });

  it("finds the video link in a message", () => {
    expect(firstLink("clip this https://youtu.be/abc please")).toBe("https://youtu.be/abc");
    expect(firstLink("no link here")).toBeNull();
  });

  it("treats the next message after an options card as its answer", () => {
    const items: AgentItem[] = [
      { type: "tool", id: "t1", name: "show_options", input: {}, status: "done" },
      { type: "text", id: "x", text: "Pick one" },
      { type: "user", id: "u1", text: "Make a series", attachments: [], created_at: null },
    ];
    expect(answeredReply(items, 0)).toBe("Make a series");
    expect(answeredReply(items.slice(0, 2), 0)).toBeNull();
  });
});
