/** When each named part of a scene appears: what the caller set, plus sensible times for whatever was left out. */
import type { PropSpec } from "../types.ts";
import { suggest } from "../nearest.ts";
import type { Report } from "./report.ts";
import type { Values } from "./scope.ts";

const FIRST_MS = 250;
const APART_MS = 350;
/** Word times are rounded; a part may land this much before its scene without anyone noticing. */
const EARLY_MS = 60;

/** Milliseconds from the scene start by name: "value", "items", "items.0", "items.0.points.1". */
export type Landings = Map<string, number>;

export function computeLandings(props: PropSpec[], values: Values, anchors: Record<string, number>, duration: number, where: string, out: Report): Landings {
  const given = readAnchors(anchors, duration, where, out);
  const landings: Landings = new Map();
  const first = Math.min(FIRST_MS, Math.round(duration / 4));

  const landList = (spec: PropSpec, path: string, entries: Values[], start: number, end: number): void => {
    const missing: string[] = [];
    let time = start;
    entries.forEach((_, i) => {
      const key = `${path}.${i}`;
      const set = given.get(key) ?? (i === 0 ? given.get(path) : undefined);
      if (set === undefined) {
        missing.push(key);
        if (i > 0) time += gap(entries.length, i, time, end, (j) => given.get(`${path}.${j}`));
      } else {
        if (i > 0 && set < time) out.warn("landing-order", `${where}.at.${key}`, `Entry ${i} of ${spec.name} lands before the one ahead of it.`, "Put the entries in the order they are spoken.");
        time = set;
      }
      landings.set(key, time);
    });
    landings.set(path, landings.get(`${path}.0`) ?? start);
    if (missing.length) warnMissing(missing);
    // Lists inside entries share out the time until the next entry.
    for (const field of spec.fields ?? []) {
      if (field.type !== "list" || !field.lands) continue;
      entries.forEach((entry, i) => {
        const inner = entry[field.name];
        const from = landings.get(`${path}.${i}`)!;
        if (Array.isArray(inner)) landList(field, `${path}.${i}.${field.name}`, inner as Values[], from, Math.max(from, landings.get(`${path}.${i + 1}`) ?? end));
      });
    }
  };

  const warnMissing = (keys: string[]): void => {
    out.warn("missing-landing", `${where}.at`, `No landing time for ${keys.join(", ")}; it appears at a default moment.`, `Set at["${keys[0]}"] to the word that says it, for example "@w12".`);
  };

  for (const spec of props) {
    if (!spec.lands) continue;
    const value = values[spec.name];
    if (spec.type === "list") {
      landList(spec, spec.name, Array.isArray(value) ? (value as Values[]) : [], first, duration);
      continue;
    }
    if (value !== undefined && !given.has(spec.name)) warnMissing([spec.name]);
    landings.set(spec.name, given.get(spec.name) ?? first);
  }

  for (const key of given.keys()) {
    if (landings.has(key)) continue;
    const known = [...landings.keys()].filter((k) => !props.some((p) => p.type === "list" && p.name === k));
    out.warn("unknown-landing", `${where}.at.${key.slice(0, 60)}`, `Nothing in this template lands at "${key.slice(0, 60)}".`, known.length ? suggest(key, known) : "Remove it.");
  }
  return landings;
}

/** How long after the previous entry this one lands: 0.35 s, or less when the next known moment is closer. */
function gap(count: number, i: number, time: number, end: number, given: (index: number) => number | undefined): number {
  let next = i + 1;
  while (next < count && given(next) === undefined) next++;
  const limit = given(next) ?? end;
  return Math.max(0, Math.min(APART_MS, Math.floor((limit - time) / (next - i + 1))));
}

function readAnchors(anchors: Record<string, number>, duration: number, where: string, out: Report): Landings {
  const given: Landings = new Map();
  for (const [key, seconds] of Object.entries(anchors)) {
    const place = `${where}.at.${key.slice(0, 60)}`;
    if (typeof seconds !== "number" || !Number.isFinite(seconds)) {
      out.error("bad-time", place, "The landing time is not a number.", "Pass seconds from the start of the scene.");
      given.set(key, 0);
      continue;
    }
    const ms = Math.round(seconds * 1000);
    if (ms >= duration) {
      out.error("landing-outside-scene", place, `It lands ${(ms / 1000).toFixed(2)} s into a scene that is ${(duration / 1000).toFixed(2)} s long, so it would never be seen.`, "End the scene later, or pick an earlier word.");
    } else if (ms < -EARLY_MS) {
      out.warn("landing-outside-scene", place, `It lands ${(-ms / 1000).toFixed(2)} s before the scene starts, so it is there from the first frame.`, "Start the scene earlier, or pick a later word.");
    }
    given.set(key, Math.min(Math.max(ms, 0), duration));
  }
  return given;
}
