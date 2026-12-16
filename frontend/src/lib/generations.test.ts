import { expect, it } from "vitest";
import { coverClipUrl } from "./generations";

it("refreshes the library cover after a save keeps the same clip ID", () => {
  const item = { id: "project", cover_clip_id: "cover", updated_at: "2026-01-01T00:00:00Z" };
  const updated = { ...item, updated_at: "2026-01-01T00:00:01Z" };
  expect(coverClipUrl(item)).toContain("/api/tasks/project/clips/cover/file?v=");
  expect(coverClipUrl(updated)).not.toEqual(coverClipUrl(item));
  expect(coverClipUrl({ ...updated, cover_clip_id: null })).toBeNull();
});
