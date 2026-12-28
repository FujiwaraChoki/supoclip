import { existsSync } from "node:fs";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { withScratch } from "../cleanup.ts";
import { FleeceError, hasErrors, type Problem } from "../errors.ts";
import { suggest } from "../nearest.ts";
import { projectSchema } from "../project/index.ts";
import { catalog, createLibrary, loadLibrary, parseTemplate, propsSchema } from "../template/index.ts";
import type { RegionName, Template } from "../types.ts";
import { usageProblem, type Command, type Outcome, type Values } from "./command.ts";
import { exampleProject, exampleTag } from "./example.ts";
import { withFleece } from "./video-commands.ts";

interface Found { template: Template; problems: Problem[]; /** Set for a template that is not in the library. */ source?: string }

/** "chart@1", "chart" for the newest version, or the path of a template file. */
async function find(name: string): Promise<Found> {
  if (name.endsWith(".html")) {
    const source = await readFile(name, "utf8").catch(() => {
      throw new FleeceError({ code: "missing-file", severity: "error", where: name, message: "There is no such file.", fix: "Check the path." });
    });
    const { template, problems } = parseTemplate(source, name);
    if (!template) throw new FleeceError(problems);
    const builtIn = loadLibrary().library.get(template.id);
    return { template, problems, ...(builtIn?.sha256 === template.sha256 ? {} : { source }) };
  }
  const { library, problems } = loadLibrary();
  const template = library.get(name) ?? library.list().find((t) => t.name === name);
  if (!template) {
    const own = problems.filter((p) => p.where.startsWith(`templates/${name.replace("@", "/")}`));
    throw new FleeceError(hasErrors(own) ? own : usageProblem(`There is no template ${name}.`, suggest(name, library.all().map((t) => t.id))));
  }
  return { template, problems: problems.filter((p) => p.where.startsWith(`templates/${template.name}/${template.version}.html`)) };
}

function list(): Outcome {
  const { library, problems } = loadLibrary();
  const templates = library.list().map(({ id, kind, use, avoid, min, max, regions }) => ({ id, kind, use, avoid, min, max, regions }));
  const text = (["scene", "caption"] as const).map((kind) => `${kind === "scene" ? "Scenes" : "Captions"}\n${templates.filter((t) => t.kind === kind).map((t) => `  ${t.id.padEnd(20)} ${t.use}`).join("\n")}`).join("\n\n");
  return { data: { templates }, text, problems };
}

async function show(name: string): Promise<Outcome> {
  const { template, problems } = await find(name);
  const { html: _, css: __, ...info } = template;
  const tag = exampleTag(template);
  return { data: { template: info, example: tag, schema: propsSchema(template) }, text: `${catalog(createLibrary([template])).split("\n\n").slice(1).join("\n\n")}\n\nIn video.html:\n${tag}`, problems };
}

async function tryOut(name: string, values: Values, signal: AbortSignal): Promise<Outcome> {
  const { template, problems, source } = await find(name);
  let props: Record<string, unknown> | undefined;
  try {
    if (typeof values.props === "string") props = JSON.parse(values.props) as Record<string, unknown>;
  } catch {
    throw new FleeceError(usageProblem("--props is not JSON.", `Write an object in single quotes, like --props '{"label": "a longer text"}'.`));
  }
  const region = values.region as RegionName | undefined;
  if (region && !template.regions.includes(region)) throw new FleeceError(usageProblem(`${template.id} is not made for the region "${region}".`, suggest(region, template.regions)));
  const out = typeof values.out === "string" ? values.out : `${template.name}-${template.version}.jpg`;
  return withScratch("try", (dir) => withFleece({}, async (fleece) => {
    const project = await exampleProject(template, { region: region ?? template.regions[0]!, dir, ...(source ? { source } : {}), ...(props ? { props } : {}), ...(typeof values.theme === "string" ? { theme: values.theme } : {}) });
    const { duration } = template.example;
    const frames = Math.min(24, Math.max(8, Math.round(duration * 4)));
    const at = typeof values.at === "string" ? values.at.split(",").map(Number) : Array.from({ length: frames }, (_, i) => (duration * (i + 0.5)) / frames);
    if (at.some((t) => !Number.isFinite(t))) throw new FleeceError(usageProblem(`--at ${String(values.at)} is not a list of seconds.`, "Write seconds separated by commas, like --at 0.5,1,2."));
    const result = await fleece.preview(project, out, { at, strict: true, signal, ...(typeof values.frames === "string" ? { framesDir: values.frames } : {}) });
    const video = typeof values.video === "string" ? values.video : undefined;
    if (video) await fleece.render(project, video, { strict: true, signal });
    return { data: { template: template.id, out, ...(video ? { video } : {}) }, text: `${out}: ${template.id}, ${at.length} frames of its example${video ? `\n${video}` : ""}`, problems: [...problems, ...result.problems.filter((p) => p.code !== "facts-unchecked")] };
  }));
}

export const templates: Command = {
  usage: "[list | show <id> | try <id>]", summary: "See the templates, and what one looks like.", arity: [0, 2],
  options: {
    out: { type: "string", short: "o", help: "try: where to put the contact sheet. Default: <name>-<version>.jpg here." },
    theme: { type: "string", help: "try: bold (default), clean or neon." },
    region: { type: "string", help: "try: top, center, bottom or full. Default: the first one the template allows." },
    props: { type: "string", help: "try: props that replace those of the example, as JSON." },
    at: { type: "string", help: "try: seconds to show, like 0.5,1,2." },
    frames: { type: "string", help: "try: also keep the frames in full size in this folder." },
    video: { type: "string", help: "try: also render the example as a video." },
  },
  examples: ["fleece templates", "fleece templates show chart@1", "fleece templates try chart@1 --theme neon --video chart.mp4", "fleece templates try templates/wow/1.html"],
  async run([action = "list", name], values, signal) {
    if (action === "list") return list();
    if (action !== "show" && action !== "try") throw new FleeceError(usageProblem(`fleece templates cannot "${action}".`, suggest(action, ["list", "show", "try"])));
    if (!name) throw new FleeceError(usageProblem(`fleece templates ${action} needs a template.`, `For example: fleece templates ${action} chart@1`));
    return action === "show" ? show(name) : tryOut(name, values, signal);
  },
};

const skeleton = (name: string): string => `<template-info name="${name}" version="1" kind="scene" min="1.2s" max="6s" regions="top center bottom"
  use="Say when this is the right choice."
  avoid="Say when another template is better."></template-info>

<prop name="title" type="text" max="24" required fact lands>What it says, in the speaker's words.</prop>
<prop name="note" type="text" max="40" fact>One more detail.</prop>

<example duration="3">{ "props": { "title": "A short title", "note": "and what it means" }, "at": { "title": 0.4 } }</example>

<style>
  .title { font-size: 150px; width: 100% }
</style>

<scene>
  <div class="loud accent title" in="pop" at="@title" sfx="pop" fit="2">{{title}}</div>
  <div class="pill" if="note" in="rise" at="@title +0.3s" fit>{{note}}</div>
</scene>
`;

export const newTemplate: Command = {
  usage: "template <name>", summary: "Start a template of your own.", arity: [2, 2],
  options: { dir: { type: "string", help: 'The folder for it. Default: "templates" here.' } },
  examples: ["fleece new template wow"],
  async run([what, name], values) {
    if (what !== "template") throw new FleeceError(usageProblem(`fleece cannot make a new "${what}".`, "Write fleece new template <name>."));
    if (!/^[a-z][a-z0-9-]*$/.test(name!)) throw new FleeceError(usageProblem(`"${name}" cannot be a template name.`, `Use small letters, digits and hyphens, like "big-quote".`));
    const file = join(typeof values.dir === "string" ? values.dir : "templates", name!, "1.html");
    if (existsSync(file)) throw new FleeceError({ code: "file-exists", severity: "error", where: file, message: "This template exists already.", fix: `Edit it, or start a new version in ${join(dirname(file), "2.html")}.` });
    await mkdir(dirname(file), { recursive: true });
    await writeFile(file, skeleton(name!));
    return { data: { file, id: `${name}@1` }, text: `${file}\nLook at it:  fleece templates try ${file}\nUse it:      <template-file src="${file}"></template-file> and <scene use="${name}@1" ...> in video.html` };
  },
};

export const schema: Command = {
  usage: "[template]", summary: "JSON Schema of a project, or of one template's props.", arity: [0, 1],
  examples: ["fleece schema > project.schema.json", "fleece schema chart@1"],
  async run([name]) {
    const result = name ? propsSchema((await find(name)).template) : projectSchema();
    return { data: { schema: result }, text: JSON.stringify(result, null, 2) };
  },
};
