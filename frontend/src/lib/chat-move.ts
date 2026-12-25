/**
 * The agent used to be a home screen; it is the Chat tab now. People who knew it there are shown the
 * way once (`ChatMoved`), then a line on the create screen points to it until they open Chat.
 * Kept in `user_feature_tours` beside the tours; read by `chat_state` in `backend/src/agent/access.py`.
 */
export const CHAT_MOVED = "chat-moved";
export const CHAT_OPENED = "chat-opened";

export function isChatMoveId(value: unknown): value is string {
  return value === CHAT_MOVED || value === CHAT_OPENED;
}

export function recordChatMove(id: typeof CHAT_MOVED | typeof CHAT_OPENED, event: "shown" | "completed" | "dismissed" = "shown") {
  void fetch("/api/feature-tours", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, event }),
    keepalive: true,
  }).catch(() => {});
}
