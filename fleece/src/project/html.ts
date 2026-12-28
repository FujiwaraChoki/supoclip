import { parseFragment, type DefaultTreeAdapterTypes as Dom } from "parse5";
import type { Problem } from "../errors.ts";
import type { Project } from "../types.ts";
import { nearest, suggest } from "../nearest.ts";
import { error } from "./problems.ts";
import { validate } from "./validate.ts";

type Json = Record<string, unknown>;
interface Attr { name: string; value: string; line: number }
interface Tag { name: string; line: number; attrs: Attr[] }

/** Turns an attribute into a value, or returns undefined when it cannot. */
type Read = (value: string) => unknown;
interface Field { key: string; read: Read; expects?: string }

const str: Read = (v) => v;
const num: Read = (v) => (v.length < 50 && /^\s*[+-]?(\d+\.?\d*|\.\d+)\s*$/.test(v) ? Number(v) : undefined);
const flag: Read = (v) => (/^(|true|on|yes)$/i.test(v.trim()) ? true : /^(false|off|no)$/i.test(v.trim()) ? false : undefined);
const as = (key: string, read: Read = str, expects?: string): Field => ({ key, read, ...(expects ? { expects } : {}) });
const text = (key: string) => as(key);
const amount = (key: string) => as(key, num, "a number without a unit");

const size: Read = (v) => {
  const m = /^\s*(\d+)\s*[x×]\s*(\d+)\s*$/i.exec(v);
  return m ? { width: Number(m[1]), height: Number(m[2]) } : undefined;
};
const box: Read = (v) => {
  const [x, y, w, h, ...rest] = v.trim().split(/\s+/).map(num);
  return [x, y, w, h].includes(undefined) || rest.length > 0 ? undefined : { x, y, w, h };
};
/** "auto", "0.4 0.5" (hold there), or "t x y [zoom] [cut]" separated by commas. */
const focus: Read = (v) => {
  if (v.trim() === "auto") return "auto";
  const keys = v.split(/[,;]/).filter((part) => part.trim() !== "").map((part) => {
    const words = part.trim().split(/\s+/);
    const ease = /^(cut|smooth)$/.test(words.at(-1)!) ? words.pop() : undefined;
    const numbers = words.map(num) as (number | undefined)[];
    if (numbers.includes(undefined) || numbers.length < 2 || numbers.length > 4) return undefined;
    const [t, x, y, zoom] = numbers.length === 2 ? [0, ...numbers] : numbers;
    return { t, x, y, ...(zoom === undefined ? {} : { zoom }), ...(ease ? { ease } : {}) };
  });
  return keys.length === 0 || keys.includes(undefined) ? undefined : keys;
};
const wordList: Read = (v) => (v.length > 20_000 ? undefined : v.match(/@?(?:[^\s'"‘’“”]+:)?(?:(['"‘“]).+?['"’”](?=[\s#.]|$)\S*|\S+)/g) ?? []);

const FOCUS = 'either "auto", "x y", or "seconds x y zoom" steps separated by commas';
const TAGS: Record<string, { required: string[]; attrs: Record<string, Field> }> = {
  fleece: { required: [], attrs: { size: as("size", size, 'a size like "1080x1920"'), fps: amount("fps"), theme: text("theme") } },
  source: { required: ["src"], attrs: { name: text("name"), src: text("path"), words: text("words"), faces: text("faces"), shots: text("shots"), subjects: text("subjects") } },
  clip: {
    required: ["from", "to"],
    attrs: {
      source: text("source"), from: text("from"), to: text("to"), speed: amount("speed"), layout: text("layout"),
      focus: as("focus", focus, FOCUS), focus2: as("focus2", focus, FOCUS), push: amount("push"), volume: amount("volume"),
    },
  },
  scene: { required: ["use", "from", "to"], attrs: { use: text("template"), from: text("start"), to: text("end"), region: text("region"), id: text("id"), evidence: text("evidence"), accent: text("accent") } },
  broll: {
    required: ["src", "from", "to"],
    attrs: { src: text("path"), from: text("start"), to: text("end"), region: text("region"), id: text("id"), offset: amount("from"), fit: text("fit"), push: amount("push"), enter: text("enter"), credit: text("credit"), subject: as("subject", box, 'four fractions, "x y width height"') },
  },
  captions: {
    required: [],
    attrs: {
      style: text("template"), position: text("position"), maxWords: amount("maxWords"), maxChars: amount("maxChars"),
      highlight: as("highlight", wordList, "a list of words"), off: as("off", flag, "true or false"),
    },
  },
  replace: { required: ["word", "with"], attrs: { word: text("word"), with: text("with") } },
  emoji: { required: ["word", "show"], attrs: { word: text("word"), show: text("show") } },
  punch: { required: ["at"], attrs: { at: text("at"), amount: amount("amount"), hold: amount("hold") } },
  audio: {
    required: [],
    attrs: {
      voice: amount("voice"), sfx: as("sfx", (v) => (flag(v) === false ? false : num(v)), 'a number, or "off"'),
      loudness: amount("loudness"), truePeak: amount("truePeak"),
    },
  },
  music: {
    required: ["src"],
    attrs: { src: text("path"), volume: amount("volume"), from: amount("from"), duck: as("duck", flag, "true or false"), fadeIn: amount("fadeIn"), fadeOut: amount("fadeOut") },
  },
  "template-file": { required: ["src"], attrs: { src: text("path") } },
  sound: { required: ["use", "at"], attrs: { use: text("sound"), at: text("at"), volume: amount("volume") } },
};

/** A video with every kind of tag needs a few hundred. The parser gets slower with every tag that is still open. */
const MAX_BYTES = 1024 * 1024;
const MAX_TAGS = 10_000;

/**
 * HTML has no self-closing custom tags: `<clip />` would swallow everything after it. Lines stay where they are.
 * The pattern matches from every "<" however the text goes on, so that nothing is read twice.
 */
const closeTags = (source: string): string =>
  source.replace(/<!--[\s\S]*?(?:-->|$)|<([a-z][\w:-]*)((?:[^<>"']+|"[^"]*"|'[^']*')*)(>?)/gi, (all, name: string | undefined, attrs: string, end: string) =>
    name !== undefined && end !== "" && attrs.endsWith("/") ? `<${name}${attrs.slice(0, -1)}></${name}>` : all);

/** Collects the project while remembering which line every part came from. */
class Reader {
  readonly problems: Problem[] = [];
  readonly lines = new Map<string, number>([["", 1]]);
  readonly project: Json = { fleece: 1, sources: {}, clips: [] };
  private readonly source: string;
  private readonly ids = new Set<string>();
  private scene: { id: string; props: Json; at: Json } | undefined;

  constructor(source: string) { this.source = source; }

  fail(code: string, line: number, message: string, fix: string, scene?: string): void {
    this.problems.push(error(code, `line ${line}`, message, fix, scene));
  }

  /** The parser lower-cases attribute names; the original spelling is in the source. */
  tag(node: Dom.Element): Tag {
    const at = node.sourceCodeLocation;
    const line = at?.startLine ?? 1;
    return {
      name: node.tagName, line,
      attrs: node.attrs.map(({ name, value }) => {
        const spot = at?.attrs?.[name];
        const written = spot ? /^[^\s=>/]+/.exec(this.source.slice(spot.startOffset, spot.endOffset))?.[0] : undefined;
        return { name: written ?? name, value, line: spot?.startLine ?? line };
      }),
    };
  }

  /** Reads the attributes a tag knows; hands the others to `other`, or reports them. */
  read(tag: Tag, scene?: string, other?: (attr: Attr) => void): Json {
    const { attrs, required } = TAGS[tag.name]!;
    const out: Json = {};
    const names = Object.keys(attrs);
    const unknown: string[] = [];
    for (const attr of tag.attrs) {
      const name = names.find((n) => n.toLowerCase() === attr.name.toLowerCase());
      if (name === undefined) {
        unknown.push(attr.name);
        if (other) other(attr);
        else {
          this.fail("unknown-attribute", attr.line, `<${tag.name}> has no attribute "${attr.name}".`, suggest(attr.name, names.filter((n) => !tag.attrs.some((a) => a.name === n))), scene);
          out[attr.name] = attr.value;
        }
        continue;
      }
      const field = attrs[name]!;
      const value = field.read(attr.value);
      if (value === undefined) this.fail("bad-value", attr.line, `${name}="${attr.value}" on <${tag.name}> is not ${field.expects}.`, `Write ${field.expects}.`, scene);
      out[field.key] = value ?? attr.value; // kept as written, so that resolveProject leaves the item out again
    }
    for (const name of required) {
      if (tag.attrs.some((a) => a.name.toLowerCase() === name)) continue;
      const typo = other && nearest(name, unknown);
      this.fail("missing-attribute", tag.line, `<${tag.name}> needs the attribute "${name}".`, typo ? `Rename "${typo}" to "${name}".` : `Add ${name}="...".`, scene);
    }
    return out;
  }

  push(key: "clips" | "scenes" | "media" | "punches", value: Json): number {
    return ((this.project[key] ??= []) as Json[]).push(value) - 1;
  }

  id(tag: Tag, prefix: string): string {
    const given = tag.attrs.find((a) => a.name.toLowerCase() === "id")?.value;
    let id = given ?? "";
    for (let n = 1; given === undefined && (id === "" || this.ids.has(id)); n++) id = `${prefix}${n}`;
    this.ids.add(id);
    return id;
  }

  mark(where: string, tag: Tag): void {
    this.lines.set(where, tag.line);
    const fields = TAGS[tag.name]?.attrs ?? {};
    for (const attr of tag.attrs) {
      const name = Object.keys(fields).find((n) => n.toLowerCase() === attr.name.toLowerCase());
      this.lines.set(`${where}.${name === undefined ? attr.name : fields[name]!.key}`, attr.line);
    }
  }

  readonly tags: Record<string, (tag: Tag) => void> = {
    source: (tag) => {
      const { name = "main", ...source } = this.read(tag);
      const sources = this.project.sources as Json;
      if (Object.hasOwn(sources, String(name))) this.fail("duplicate-id", tag.line, `There are two sources called "${name}".`, 'Give each <source> its own name="...".');
      sources[String(name)] = source;
      this.mark(`sources.${name}`, tag);
    },
    clip: (tag) => this.mark(`clips.${this.push("clips", this.read(tag))}`, tag),
    broll: (tag) => {
      const id = this.id(tag, "broll");
      this.push("media", { ...this.read(tag, id), id });
      this.mark(`media.${id}`, tag);
    },
    punch: (tag) => this.mark(`punches.${this.push("punches", this.read(tag))}`, tag),
    captions: (tag) => {
      const { off, ...captions } = this.read(tag);
      this.project.captions = off === true ? false : captions;
      this.mark("captions", tag);
    },
    replace: (tag) => {
      const { word, with: spelling } = this.read(tag);
      const captions = (this.project.captions ||= {}) as Json;
      if (typeof word === "string") ((captions.replace ??= {}) as Json)[word] = spelling ?? "";
      this.lines.set("captions.replace", tag.line);
    },
    emoji: (tag) => {
      const { word, show } = this.read(tag);
      const captions = (this.project.captions ||= {}) as Json;
      if (typeof word === "string") ((captions.emojis ??= {}) as Json)[word] = show ?? "";
      this.lines.set("captions.emojis", tag.line);
    },
    // Its name and version are inside the file, which loadProject opens.
    "template-file": (tag) => {
      const { path } = this.read(tag);
      if (typeof path === "string") ((this.project.templates ??= {}) as Json)[path] = path;
      this.lines.set(`templates["${path}"]`, tag.line);
    },
    audio: (tag) => { this.mark("audio", tag); Object.assign(this.audio(), this.read(tag)); },
    music: (tag) => { this.audio().music = this.read(tag); this.mark("audio.music", tag); },
    sound: (tag) => {
      const sounds = (this.audio().sounds ??= []) as Json[];
      this.mark(`audio.sounds.${sounds.push(this.read(tag)) - 1}`, tag);
    },
    scene: (tag) => {
      const template = tag.attrs.find((a) => a.name.toLowerCase() === "use")?.value;
      const id = this.id(tag, template?.replace(/@.*/, "").replace(/[^\w-]/g, "") || "scene");
      const scene = { id, props: {} as Json, at: {} as Json };
      const { evidence, accent, ...known } = this.read(tag, id, (attr) => {
        const landing = /^at-(.+)$/i.exec(attr.name)?.[1];
        if (landing === undefined) scene.props[attr.name] = attr.value;
        else scene.at[landing] = attr.value;
        this.lines.set(`scenes.${id}.${landing === undefined ? "props" : "at"}.${landing ?? attr.name}`, attr.line);
      });
      this.scene = scene;
      const screen = typeof evidence === "string" ? /^\s*screen:\s*/i.exec(evidence) : null;
      this.push("scenes", {
        ...known, id, props: scene.props, at: scene.at,
        ...(typeof evidence === "string" ? { evidence: { kind: screen ? "screen" : "speech", text: evidence.slice(screen?.[0].length ?? 0) } } : {}),
        ...(accent === undefined ? {} : { colors: { accent } }),
      });
      this.mark(`scenes.${id}`, tag);
      this.lines.set(`scenes.${id}.colors`, tag.attrs.find((a) => a.name === "accent")?.line ?? tag.line);
    },
  };

  private audio(): Json { return (this.project.audio ??= {}) as Json; }

  /** `<item>` belongs to the prop "items"; any other element to the list prop it is named after. */
  entry(tag: Tag): void {
    const scene = this.scene!;
    const prop = tag.name === "item" ? "items" : tag.name;
    if (!Array.isArray(scene.props[prop])) scene.props[prop] = [];
    const list = scene.props[prop] as Json[];
    const fields: Json = {};
    for (const attr of tag.attrs) {
      if (attr.name.toLowerCase() === "at") scene.at[`${prop}.${list.length}`] = attr.value;
      else fields[attr.name] = attr.value;
      this.lines.set(`scenes.${scene.id}.${attr.name === "at" ? `at.${prop}.${list.length}` : `props.${prop}.${list.length}.${attr.name}`}`, attr.line);
    }
    this.lines.set(`scenes.${scene.id}.props.${prop}.${list.length}`, tag.line);
    list.push(fields);
  }

  /**
   * Every known tag starts a new part wherever it is nested, so a tag that was never closed cannot swallow
   * the ones after it.
   */
  walk(root: Dom.Element): void {
    for (const node of inside(root)) {
      if (node.nodeName === "#text") {
        const { value } = node as Dom.TextNode, words = value.trim();
        const line = (node.sourceCodeLocation?.startLine ?? 1) + (/^\s*/.exec(value)![0].split("\n").length - 1);
        if (words !== "") this.fail("stray-text", line, `“${words.slice(0, 40)}” stands between the tags, where nothing reads it.`, `Put it in an attribute, for example <item label="${words.slice(0, 20)}"></item>.`, this.scene?.id);
      }
      if (!("tagName" in node)) continue;
      const tag = this.tag(node);
      const known = Object.hasOwn(this.tags, tag.name) ? this.tags[tag.name] : undefined;
      if (known) {
        this.scene = undefined;
        known(tag);
      } else if (this.scene) this.entry(tag);
      else this.fail("unknown-tag", tag.line, `<${tag.name}> is not known here.`, suggest(tag.name, Object.keys(this.tags)));
    }
  }
}

/** Everything inside an element in reading order. Without recursion: thousands of unclosed tags are thousands of levels. */
function* inside(root: Dom.ParentNode): Generator<Dom.ChildNode> {
  const left = root.childNodes.toReversed();
  for (let node = left.pop(); node; node = left.pop()) {
    yield node;
    if ("childNodes" in node) left.push(...node.childNodes.toReversed());
  }
}

export interface ParsedVideo {
  project?: Project;
  problems: Problem[];
  /** Every file that was read for it. */
  files?: string[];
  /** Adds the line to a place in the project: "scenes.stat1.start" becomes "video.html:12 (scenes.stat1.start)". */
  locate?: (where: string) => string;
}

/** Reads video.html as written. `words`, `faces`, `shots`, `subjects` and templates still hold the names of their files; loadProject reads those. */
export function parseVideoHtml(source: string, file = "video.html"): ParsedVideo {
  if (Buffer.byteLength(source) > MAX_BYTES || (source.match(/<[a-z]/gi)?.length ?? 0) > MAX_TAGS) {
    return { problems: [error("project-too-big", file, `This is larger than ${MAX_BYTES / 1024 / 1024} MB or has more than ${MAX_TAGS} tags.`, "Keep the transcript, faces and shots in files of their own, and name those here.")] };
  }
  const closed = closeTags(source);
  const reader = new Reader(closed);
  const root = [...inside(parseFragment(closed, { sourceCodeLocationInfo: true }))].find((node): node is Dom.Element => node.nodeName === "fleece");
  if (!root) return { problems: [error("no-fleece", file, "There is no <fleece> element.", 'Put everything inside <fleece size="1080x1920"> ... </fleece>.')] };

  const tag = reader.tag(root);
  Object.assign(reader.project, reader.read(tag));
  reader.mark("", tag);
  reader.lines.set("", tag.line);
  reader.walk(root);

  const lineOf = (where: string): number | undefined => {
    for (let path = where; path !== ""; path = path.slice(0, Math.max(0, path.lastIndexOf(".")))) {
      const line = reader.lines.get(path) ?? reader.lines.get(`.${path}`);
      if (line !== undefined) return line;
    }
    return undefined;
  };
  const reported = new Set(reader.problems.map((p) => p.where));
  const checked = validate(reader.project, { files: true });
  const problems = [
    ...reader.problems.map((p) => ({ ...p, where: `${file}:${p.where.slice(5)}` })),
    ...checked.problems.filter((p) => !reported.has(`line ${lineOf(p.where) ?? tag.line}`)).map((p) => ({ ...p, where: `${file}:${lineOf(p.where) ?? tag.line} (${p.where})` })),
  ];
  const usable = checked.project && !reader.problems.some((p) => p.scene === undefined);
  const locate = (where: string): string => (lineOf(where) === undefined ? where : `${file}:${lineOf(where)} (${where})`);
  return { ...(usable ? { project: checked.project } : {}), problems, locate };
}
