import { createLearnKey } from "@/lib/style-learning";

/** The key in the prompt for somebody's agent, for one run. It is shown by the server once, so this tab remembers it. */
type LearnKey = { key: string; expires_at: string };

const nameFor = (run: string) => `supoclip.learnKey.${run}`;
/** One that is about to stop working is no use to an agent that only starts now. */
const SPARE_MS = 60 * 60 * 1000;
const pending = new Map<string, Promise<string>>();

/** The key this tab already has, if it still works for a while. */
export function rememberedKey(run: string, now = Date.now()): string | null {
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(nameFor(run)) ?? "null") as LearnKey | null;
    return stored && Date.parse(stored.expires_at) - now > SPARE_MS ? stored.key : null;
  } catch {
    return null;
  }
}

/** The key for this run, made the first time somebody needs it. Asking twice at once makes one. */
export function learnKey(run: string): Promise<string> {
  const known = rememberedKey(run);
  if (known) return Promise.resolve(known);
  let request = pending.get(run);
  if (!request) {
    request = createLearnKey(run).then((made) => {
      try { window.sessionStorage.setItem(nameFor(run), JSON.stringify(made)); } catch { /* storage blocked: the next copy makes another */ }
      return made.key;
    }).finally(() => pending.delete(run));
    pending.set(run, request);
  }
  return request;
}

export function forgetKey(run: string) {
  try { window.sessionStorage.removeItem(nameFor(run)); } catch { /* nothing to forget */ }
}
