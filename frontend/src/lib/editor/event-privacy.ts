import type { CaptureResult } from "posthog-js";
import type { ProductEvents } from "@/lib/analytics";

// The SDK enriches events with the current URL, referrer and landing page.
// Those can include clip IDs, share tokens or the user's source link.
const fields = {
  editor_opened: ["clip_count"],
  editor_ready: ["wait_ms", "has_draft"],
  editor_first_change: ["action", "elapsed_ms"],
  ai_edit_submitted: ["outcome"],
  clip_downloaded: ["surface", "format"],
  clips_zip_downloaded: ["surface"],
  clip_shared: ["scope", "clip_count"],
} satisfies { [K in keyof ProductEvents]?: (keyof ProductEvents[K])[] };

const transport = new Set([
  "token", "distinct_id", "$device_id", "$user_id", "$session_id", "$window_id",
  "$lib", "$lib_version", "$is_identified", "$process_person_profile", "platform",
]);

export function limitEditorEvent(event: CaptureResult): CaptureResult {
  if (!Object.prototype.hasOwnProperty.call(fields, event.event)) return event;
  const allowed: string[] = fields[event.event as keyof typeof fields];
  const properties = Object.fromEntries(Object.entries(event.properties).filter(([key]) =>
    transport.has(key) || allowed.includes(key)));
  return { uuid: event.uuid, timestamp: event.timestamp, event: event.event, properties };
}
