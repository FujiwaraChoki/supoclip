import { existsSync } from "node:fs";
import { join } from "node:path";
import { runFfmpeg } from "../media/index.ts";
import type { Project, PropSpec, RegionName, Template, Word } from "../types.ts";

/**
 * A project that shows one template's example over plain footage that is dark on one side and bright on the other, so
 * that a look which only works on one of them gives itself away.
 */
export async function exampleProject(template: Template, options: { region: RegionName; theme?: string; props?: Record<string, unknown>; source?: string; dir: string }): Promise<Project> {
  const { duration, at = {} } = template.example;
  const { region, theme, source, dir } = options;
  const footage = join(dir, "footage.mp4"), picture = join(dir, "picture.png");
  if (!existsSync(footage)) {
    await runFfmpeg(["-f", "lavfi", "-i", `gradients=size=1080x1920:rate=30:duration=${duration + 0.1}:c0=0x1d2b33:c1=0xe9dcc6:x0=0:y0=300:x1=1080:y1=1500:nb_colors=2:speed=0.00001:seed=1`,
      "-c:v", "libx264", "-preset", "ultrafast", "-g", "15", "-pix_fmt", "yuv420p", footage]);
    await runFfmpeg(["-f", "lavfi", "-i", "testsrc2=size=900x1100", "-frames:v", "1", "-update", "1", picture]);
  }
  const props = withPictures(template.props, { ...template.example.props, ...options.props }, picture);
  const project: Project = { fleece: 1, sources: { main: { path: footage } }, clips: [{ from: 0, to: duration }], ...(theme ? { theme } : {}), ...(source ? { templates: { [template.id]: source } } : {}) };
  if (template.kind === "scene") {
    return { ...project, captions: false, scenes: [{ id: "example", template: template.id, start: 0, end: duration, region, props, at }] };
  }
  const list = props.words as { text: string; key?: boolean }[];
  const start = (i: number): number => at[`words.${i}`] ?? (duration * i) / list.length;
  const words = list.map(({ text }, i): Word => ({ text, start: start(i), end: Math.min(duration, i + 1 < list.length ? start(i + 1) : duration - 0.05) }));
  return {
    ...project, sources: { main: { path: footage, words } },
    captions: { template: template.id, position: region === "full" ? "auto" : region, maxWords: 20, maxChars: 120, highlight: list.flatMap((w, i) => (w.key ? [`@w${i}`] : [])) },
  };
}

/** Examples name pictures that exist nowhere, so a test picture stands in. */
function withPictures(specs: PropSpec[], props: Record<string, unknown>, picture: string): Record<string, unknown> {
  const value = (spec: PropSpec | undefined, given: unknown): unknown => {
    if (spec?.type === "image" && typeof given === "string") return existsSync(given) ? given : picture;
    if (spec?.type === "list" && Array.isArray(given)) return given.map((entry) => withPictures(spec.fields ?? [], entry as Record<string, unknown>, picture));
    return given;
  };
  return Object.fromEntries(Object.entries(props).map(([name, given]) => [name, value(specs.find((s) => s.name === name), given)]));
}

const attribute = (name: string, value: unknown): string => ` ${name}="${String(value).replaceAll("&", "&amp;").replaceAll('"', "&quot;")}"`;

/** The example the way it is written in video.html. */
export function exampleTag({ id, kind, example }: Template): string {
  if (kind === "caption") return `<captions style="${id}"></captions>`;
  const { props, at = {}, duration } = example;
  const plain = Object.entries(props).filter(([, v]) => !Array.isArray(v)).map(([k, v]) => attribute(k, v) + (at[k] === undefined ? "" : attribute(`at-${k}`, `${at[k]}s`)));
  const entries = Object.entries(props).flatMap(([name, list]) => (Array.isArray(list) ? list as Record<string, unknown>[] : []).map((entry, i) =>
    `  <${name === "items" ? "item" : name}${Object.entries(entry).map(([k, v]) => attribute(k, v)).join("")}${at[`${name}.${i}`] === undefined ? "" : attribute("at", `${at[`${name}.${i}`]}s`)}></${name === "items" ? "item" : name}>\n`));
  return `<scene use="${id}" from="0s" to="${duration}s"${plain.join("")}>${entries.length > 0 ? `\n${entries.join("")}` : ""}</scene>`;
}
