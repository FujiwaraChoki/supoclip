import type { Problem } from "../errors.ts";
import type { Box, RegionName, SceneItem, Template, TimeExpr } from "../types.ts";
import { captionHome, chooseRegion, meet, overlap, type FacesAt, type FrameLayout, type Placed, type CaptionSlot } from "../layout/index.ts";
import { nearest } from "../nearest.ts";
import { error, seconds, warning } from "./problems.ts";
import { wordAt, type Timeline } from "./timeline.ts";

/** A scene appears this long before its first part lands, so the eye is already there. */
const LEAD = 0.1;
/** A scene that would outlast a cut by less than this ends with the cut. */
const HANG = 0.45;
/** Up to this much too long, too short or overlapping is put right without a word. */
const TOLERANCE = 0.5;

export interface TimedScene {
  scene: SceneItem;
  template: Template;
  start: number;
  end: number;
  /** Landing times on the video, by name. */
  landings: Record<string, number>;
}

/** `<item>` always arrives as "items". When the template calls its only list something else, that is what was meant. */
export function nameList(scene: SceneItem, template: Template): SceneItem {
  const lists = template.props.filter((p) => p.type === "list");
  const name = lists.length === 1 ? lists[0]!.name : "items";
  if (name === "items" || !Array.isArray(scene.props.items) || name in scene.props || template.props.some((p) => p.name === "items")) return scene;
  const { items, ...props } = scene.props;
  const at = Object.fromEntries(Object.entries(scene.at ?? {}).map(([key, time]) => [key.replace(/^items(?=\.|$)/, name), time]));
  return { ...scene, props: { ...props, [name]: items }, at };
}

/** True when everything the scene shows lands at a given moment, so nothing is there to see before the first one. */
function onlyLandings(scene: SceneItem, template: Template): boolean {
  const filled = template.props.filter((p) => { const v = scene.props[p.name]; return v !== undefined && v !== "" && p.type !== "boolean" && p.type !== "choice" && p.type !== "color"; });
  return filled.length > 0 && filled.every((p) => p.lands && Object.keys(scene.at ?? {}).some((key) => key === p.name || key === `${p.name}.0`));
}

/** Finds out when a scene runs and tidies its edges. `cuts` are the moments the picture changes. */
export function timeScene(scene: SceneItem, template: Template, timeline: Timeline, cuts: number[]): { timed?: TimedScene; problems: Problem[] } {
  const where = `scenes.${scene.id}`;
  const problems: Problem[] = [];
  const at = (expr: TimeExpr, key: string, after?: number): number | undefined => {
    const { seconds: t, problem } = timeline.time(expr, `${where}.${key}`, { scene: scene.id, ...(after === undefined ? {} : { after }) });
    if (problem) problems.push(problem);
    return t;
  };
  const fail = (code: string, key: string, message: string, fix: string) => problems.push(error(code, `${where}.${key}`, message, fix, scene.id));

  const asked = at(scene.start, "start");
  const until = at(scene.end, "end", asked);
  const landings: Record<string, number> = {};
  for (const [key, expr] of Object.entries(scene.at ?? {})) {
    const t = at(expr, `at.${key}`, asked === undefined ? undefined : asked - TOLERANCE);
    if (t !== undefined) landings[key] = t;
  }
  if (problems.length > 0 || asked === undefined || until === undefined) return { problems };
  if (until <= asked) {
    fail("scene-empty", "end", `The scene ends at ${seconds(until)}, before it starts at ${seconds(asked)}.`, `Set the end to ${wordAt(timeline.words, asked + template.min, "after")} or later.`);
    return { problems };
  }

  let start = asked, end = until;
  const times = Object.values(landings);
  const first = Math.min(...times), last = Math.max(...times);
  for (const [key, t] of Object.entries(landings)) {
    if (t < asked - TOLERANCE) fail("landing-outside-scene", `at.${key}`, `"${key}" lands at ${seconds(t)}, before the scene starts at ${seconds(asked)}.`, `Start the scene at ${wordAt(timeline.words, t, "before")}, or use a later word.`);
    if (t > until + TOLERANCE) fail("landing-outside-scene", `at.${key}`, `"${key}" lands at ${seconds(t)}, after the scene ends at ${seconds(until)}.`, `End the scene at ${wordAt(timeline.words, t + template.hold, "after")}, or use an earlier word.`);
  }
  if (problems.length > 0) return { problems };

  if (times.length > 0) {
    if (first < start + LEAD || onlyLandings(scene, template)) start = Math.max(0, first - LEAD);
    end = Math.min(timeline.duration, Math.max(end, last + template.hold));
  }
  const cut = cuts.find((t) => t < end - 1e-6 && t > end - HANG);
  if (cut !== undefined && cut - start >= template.min && !(cut < last + template.hold / 2)) end = cut;

  [start, end] = [Math.floor(start * timeline.fps + 1e-6) / timeline.fps, timeline.snap(end)];
  const length = end - start;
  if (length < template.min) {
    if (template.min - length > TOLERANCE) {
      fail("scene-too-short", "end", `The scene lasts ${seconds(length)}; ${template.id} needs at least ${seconds(template.min)}.`,
        start + template.min > timeline.duration ? `Start it at ${wordAt(timeline.words, timeline.duration - template.min, "before")} or earlier.` : `End it at ${wordAt(timeline.words, start + template.min, "after")} or later.`);
    }
    end = Math.min(timeline.duration, Math.ceil((start + template.min) * timeline.fps - 1e-6) / timeline.fps);
    start = Math.max(0, Math.min(start, timeline.snap(end - template.min)));
  } else if (length > template.max) {
    if (length - template.max > TOLERANCE + LEAD || last > start + template.max - template.hold / 2) {
      fail("scene-too-long", "end", `The scene lasts ${seconds(length)}; ${template.id} may stay for ${seconds(template.max)} at most.`, `End it at ${wordAt(timeline.words, start + template.max, "before")} or earlier, or split it into two scenes.`);
    }
    end = Math.floor((start + template.max) * timeline.fps + 1e-6) / timeline.fps;
  }
  return problems.length > 0 ? { problems } : { timed: { scene, template, start, end, landings }, problems };
}

export interface Surroundings {
  layout: FrameLayout;
  faces: FacesAt[];
  /** Scenes that already have their place. */
  others: (Placed & { id: string })[];
  /** Where captions want to be; undefined when there are none. */
  captions: "auto" | CaptionSlot | undefined;
}

/** The template of the headline. Many people watch without sound, and the first seconds decide: captions run beside it from the first word. */
export const OPENING = "hook";

/** Nobody covers the face of the person talking with a card. More than this, and the scene is not worth it. */
const HIDES = 0.25;
/** The same for the words the picture shows itself: two texts on top of each other are both lost. */
const HIDES_WORDS = 0.5;

/** Picks the scene's region and refuses one that another scene is using at the same time. */
export function placeScene(timed: TimedScene, { layout, faces, others, captions }: Surroundings): { place?: { region: RegionName; box: Box }; problems: Problem[] } {
  const { scene, template, start, end } = timed;
  const where = `scenes.${scene.id}.region`;
  const problems: Problem[] = [];
  const asked = scene.region ?? "auto";
  if (asked !== "auto" && template.regions.includes(asked)) {
    const other = others.find((o) => meet(o, timed) && overlap(o.box, layout.regions[asked]) > 0);
    if (!other) return { place: { region: asked, box: layout.regions[asked] }, problems };
    problems.push(error("scene-overlap", where, `Scenes "${other.id}" and "${scene.id}" share the screen from ${seconds(Math.max(start, other.start))} to ${seconds(Math.min(end, other.end))} and would cover each other.`, `Start "${scene.id}" after ${seconds(other.end)}, end "${other.id}" earlier, or use another region.`, scene.id));
    return { problems };
  }
  if (asked !== "auto") {
    problems.push(warning("region-not-allowed", where, `${template.id} is not made for the region "${asked}", so a free one was chosen.`, `Use ${nearest(asked, template.regions) ?? template.regions.join(" or ")}, or "auto".`, scene.id));
  }
  const choose = (places: FrameLayout) => chooseRegion({ start, end, regions: template.regions }, places, faces, others, captions);
  const titles = (boxes: Box[]): FrameLayout => ({ ...layout, scenePlaces: boxes.map((box) => ({ region: "center" as const, box })) });
  let place;
  if (template.name === OPENING) {
    // Captions have one place for the whole video: the headline is the one that makes room.
    const home = captions && captionHome(layout, faces, captions);
    // Right above the captions, on somebody's chest, there is often just the room it needs, between two of the usual heights.
    const above = home && layout.titlePlaces.slice(0, 1).map((box) => ({ ...box, y: home.y - box.h })).filter((box) => box.y >= Math.min(...layout.titlePlaces.map((b) => b.y)));
    const heights = [...layout.titlePlaces, ...(above ?? [])];
    place = home && choose(titles(heights.filter((box) => overlap(box, home) === 0)));
    if (!place || place.hidden > HIDES) place = choose(titles(heights));
  } else {
    place = choose(layout);
  }
  if (!place) problems.push(error("scene-overlap", where, `Other scenes fill every region ${template.id} can use between ${seconds(start)} and ${seconds(end)}.`, `Start "${scene.id}" after ${seconds(Math.max(...others.filter((o) => meet(o, timed)).map((o) => o.end)))}, or remove one of the scenes.`, scene.id));
  if (place && !template.verbatim && place.hidden > HIDES) {
    problems.push(warning("scene-hides-face", where, `Everywhere ${template.id} could stand between ${seconds(start)} and ${seconds(end)}, it would lie on somebody's face, so it was left out.`, "Move it to a moment with room beside the face, or name a region to show it all the same.", scene.id));
    return { problems };
  }
  if (place && !template.verbatim && template.name !== OPENING && place.written > HIDES_WORDS) {
    problems.push(warning("scene-hides-words", where, `Everywhere ${template.id} could stand between ${seconds(start)} and ${seconds(end)}, it would lie on words the picture shows, so it was left out.`, "Move it to a moment without text in the picture, or name a region to show it all the same.", scene.id));
    return { problems };
  }
  return place ? { place: { region: place.region, box: place.box }, problems } : { problems };
}

/** Neighbours that touch by a moment share it out: the earlier one leaves when the later one arrives. */
export function untangle(scenes: TimedScene[]): void {
  scenes.sort((a, b) => a.start - b.start);
  scenes.forEach((scene, i) => {
    for (const earlier of scenes.slice(0, i)) {
      const over = earlier.end - scene.start;
      const lastLanding = Math.max(earlier.start, ...Object.values(earlier.landings));
      if (over > 0 && over <= TOLERANCE && scene.start - earlier.start >= earlier.template.min && scene.start > lastLanding + LEAD) earlier.end = scene.start;
    }
  });
}
