import type { ShowMood, Stage, StyleCard } from "../learning-show";
import { COLUMNS, cover, drawBlank, inkOf, type Levels, ROWS } from "./pictures";
import { CAROUSEL, DRIFT, type Ring, RINGS, ringOf, spreadOnRings } from "./rings";
import { DOT_VERTEX, FILM_FRAGMENT, FILM_VERTEX, FRAGMENT, WORD_VERTEX } from "./shaders";
import { fitWords, isWide, LINE_HEIGHT } from "./words";

export type GalaxyClip = { id: string; poster: string | null; video: string | null };
type Vec = [number, number, number];

const DOTS = COLUMNS * ROWS;
const HALF = DOTS / 2;
const BALL = 26000;
const STARS = 2600;
const DRIFTING = RINGS.length;
const WAITING = RINGS.length + 1;
const ALL_RINGS: readonly Ring[] = [...RINGS, DRIFT, CAROUSEL];
const NOWHERE: [number, number] = [-999, -999];

const mix = (a: number, b: number, t: number) => a + (b - a) * t;
const clamp = (x: number, low = 0, high = 1) => Math.max(low, Math.min(high, x));
const smooth = (t: number) => t * t * (3 - 2 * t);

/** A spring that never overshoots: changing where something goes never makes it jerk. */
type Spring = { x: number; v: number; to: number; k: number };
type Tween = { object: Record<string, number>; key: string; from: number; to: number; start: number | null; seconds: number };

type Sheet = {
  id: string; cell: number;
  /** Its place while it waits, and on its ring. */
  home: number; angle: Spring;
  /** 1 at the front, 1 on a ring, 1 once it has moved over from the ring before. */
  front: Spring; placed: Spring; moved: Spring;
  ring: number; ringBefore: number; side: number;
  /** Gathered, dissolved into its ring, morphed into its style, seen at all: 0 to 1. */
  gathered: number; dissolved: number; morphed: number; fade: number;
  at: Vec; width: number; yaw: number; alpha: number;
  card: StyleCard | null; coverCell: number;
};

/** Any CSS colour as red, green and blue from 0 to 1. */
function rgb(color: string): Vec {
  const context = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true })!;
  context.fillStyle = color;
  context.fillRect(0, 0, 1, 1);
  const [r, g, b] = context.getImageData(0, 0, 1, 1).data;
  return [r / 255, g / 255, b / 255];
}

function programOf(gl: WebGLRenderingContext, vertex: string, fragment: string, attributes: string[]) {
  const program = gl.createProgram()!;
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  attributes.forEach((name, index) => gl.bindAttribLocation(program, index, name));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? "shader");
  const places = new Map<string, WebGLUniformLocation | null>();
  const place = (name: string) => {
    if (!places.has(name)) places.set(name, gl.getUniformLocation(program, name));
    return places.get(name)!;
  };
  const set = (name: string, a: number, b?: number, c?: number, d?: number) => {
    if (d !== undefined) gl.uniform4f(place(name), a, b!, c!, d);
    else if (c !== undefined) gl.uniform3f(place(name), a, b!, c);
    else if (b !== undefined) gl.uniform2f(place(name), a, b);
    else gl.uniform1f(place(name), a);
  };
  return { program, set };
}

/** One buffer: a clip's dots (first the half that stays, then the half that turns to dust), the mascot, the stars, two rectangles. */
function dotData() {
  const data: number[] = [];
  for (const dust of [0, 1]) {
    for (let y = 0; y < ROWS; y++) {
      for (let x = 0; x < COLUMNS; x++) {
        if ((x + y) % 2 === dust) data.push((x + 0.5) / COLUMNS, (y + 0.5) / ROWS, Math.random(), Math.random(), Math.random(), dust);
      }
    }
  }
  for (let i = 0; i < BALL; i++) {
    const z = 1 - (2 * (i + 0.5)) / BALL;
    const around = i * 2.399963;
    const s = Math.sqrt(1 - z * z);
    data.push(0, 0, s * Math.cos(around), s * Math.sin(around), z, 0);
  }
  for (let i = 0; i < STARS; i++) data.push(0, 0, Math.random(), Math.random(), Math.random(), 0);
  for (const [x, y] of [[0, 0], [1, 0], [0, 1], [1, 1]]) data.push(x, y, 0, 0, 0, 0);
  return new Float32Array(data);
}
const QUAD = DOTS + BALL + STARS;

/**
 * The galaxy: every clip as a sheet of dots, orbiting the mascot that looks at them. What was learned from a clip
 * turns half of it into dust along the ring of its style.
 *
 * `host` is the whole screen, `box` the place for the words in it. The canvas reaches under whatever is left of the
 * screen, so the dust drifts out there. Answers null where the dots can't be drawn, and calls `onLost` when that
 * stops being possible. `contained`: it stays inside `host`, which may be growing into its place, like a dialog.
 */
export function createGalaxy({ host, box, clips, contained = false, onLost }: {
  host: HTMLElement; box: HTMLElement; clips: GalaxyClip[]; contained?: boolean; onLost: (tooSlow: boolean) => void;
}): Stage | null {
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:absolute;top:0;max-width:none;pointer-events:none";
  const gl = canvas.getContext("webgl", { antialias: false, premultipliedAlpha: true, powerPreference: "high-performance" });
  if (!gl || !gl.getParameter(gl.MAX_VERTEX_TEXTURE_IMAGE_UNITS)) return null;
  let dots: ReturnType<typeof programOf>;
  let letters: ReturnType<typeof programOf>;
  let projector: ReturnType<typeof programOf>;
  try {
    dots = programOf(gl, DOT_VERTEX, FRAGMENT, ["uv", "q"]);
    letters = programOf(gl, WORD_VERTEX, FRAGMENT, ["a", "b", "k"]);
    projector = programOf(gl, FILM_VERTEX, FILM_FRAGMENT, ["uv"]);
  } catch {
    return null;
  }
  const u = dots.set;
  let gone = false;
  let frame = 0;
  const timers = new Set<number>();
  const later = (ms: number, run: () => void) => {
    const timer = window.setTimeout(() => { timers.delete(timer); run(); }, ms);
    timers.add(timer);
  };

  gl.enable(gl.BLEND);
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  const mainBuffer = gl.createBuffer();
  const wordBuffer = gl.createBuffer();
  const bindDots = () => {
    gl.useProgram(dots.program);
    gl.bindBuffer(gl.ARRAY_BUFFER, mainBuffer);
    gl.disableVertexAttribArray(2);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 24, 0);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 24, 8);
  };
  gl.bindBuffer(gl.ARRAY_BUFFER, mainBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, dotData(), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.enableVertexAttribArray(1);

  // Colours and sizes come from the page.
  let tone: Vec = [0, 0, 0];
  let paper: Vec = [1, 1, 1];
  /** A dark page: the dots are light, so they stand for what is light in a picture. */
  let lightDots = false;
  const size = { left: 0, width: 0, height: 0, foot: 0, box: { x: 0, y: 0, width: 0, height: 0 } };
  const measure = () => {
    const outer = host.getBoundingClientRect();
    const inner = box.getBoundingClientRect();
    const before = JSON.stringify(size);
    size.left = contained ? 0 : Math.max(0, outer.left);
    size.width = contained ? host.offsetWidth : outer.width;
    size.height = contained ? host.offsetHeight : outer.height;
    size.foot = contained ? box.offsetHeight : outer.bottom - inner.top;
    size.box = { x: inner.left - outer.left, y: inner.top - outer.top, width: inner.width, height: inner.height };
    if (JSON.stringify(size) === before) return;
    canvas.style.left = `${-size.left}px`;
    canvas.style.width = `${size.left + size.width}px`;
    canvas.style.height = `${size.height}px`;
    if (said.text) write(said.text, true);
  };

  // --- the words ---
  const pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
  const fontFamily = getComputedStyle(host).fontFamily;
  const said = { text: "", to: [] as Vec[], count: 0, start: 0 };
  const setFont = (px: number, wide: boolean) => {
    pen.font = `600 ${px}px ${fontFamily}`;
    if ("letterSpacing" in pen) pen.letterSpacing = wide ? "0px" : `${-px * 0.035}px`;
  };
  const dotsOf = (text: string): Vec[] => {
    const { box: area } = size;
    if (area.width < 40 || area.height < 12) return [];
    const wide = isWide(text);
    setFont(100, wide);
    const { rows, size: px } = fitWords(text, (part) => pen.measureText(part).width / 100, {
      width: area.width - 8, height: area.height, size: clamp(Math.min(size.width * 0.042, size.height * 0.062), 30, 72),
    });
    if (!rows.length) return [];
    // The distance between two dots: finer for small letters, or they can't be read.
    const step = px > 36 ? Math.max(1.55, px / 24) : Math.max(1, px / 23);
    const line = px * LINE_HEIGHT;
    const width = Math.ceil(area.width / step);
    const height = Math.ceil((line * rows.length + px * 0.2) / step);
    pen.canvas.width = width;
    pen.canvas.height = height;
    pen.setTransform(1 / step, 0, 0, 1 / step, 0, 0);
    setFont(px, wide);
    pen.textAlign = "center";
    pen.textBaseline = "alphabetic";
    rows.forEach((row, index) => pen.fillText(row, area.width / 2, px * 0.88 + index * line));
    const { data } = pen.getImageData(0, 0, width, height);
    const out: Vec[] = [];
    for (let x = 0; x < width; x++) {
      for (let y = 0; y < height; y++) {
        const alpha = data[(y * width + x) * 4 + 3] / 255;
        if (alpha > 0.12) out.push([size.left + area.x + (x + 0.5) * step, area.y + (y + 0.5) * step, step * 0.7 * Math.sqrt(alpha)]);
      }
    }
    return out;
  };
  const write = (text: string, now = false) => {
    const to = dotsOf(text);
    const old = said.to;
    const count = Math.max(to.length, old.length);
    const width = size.left + size.width;
    // Where dot i of a longer sentence is in a shorter one, and whether another dot is already there.
    const share = (list: Vec[], i: number) => (list.length >= count ? i : Math.floor((i * list.length) / count));
    const doubled = (list: Vec[], i: number) => i > 0 && list.length < count && share(list, i) === share(list, i - 1);
    const data = new Float32Array(count * 8);
    for (let i = 0; i < count; i++) {
      const a = old.length ? old[share(old, i)] : [Math.random() * width, size.height * (0.5 + Math.random() * 0.5), 0.6];
      const b = to.length ? to[share(to, i)] : [a[0], a[1], 0];
      data.set([a[0], a[1], doubled(old, i) ? 0 : a[2], b[0], b[1], doubled(to, i) ? 0 : b[2], Math.random(), Math.random()], i * 8);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, wordBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
    Object.assign(said, { text, to, count, start: performance.now() - (now ? 9000 : 0) });
  };
  const drawWords = (time: number, density: number) => {
    if (!said.count) return;
    gl.useProgram(letters.program);
    gl.bindBuffer(gl.ARRAY_BUFFER, wordBuffer);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 32, 0);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 32, 12);
    gl.vertexAttribPointer(2, 2, gl.FLOAT, false, 32, 24);
    letters.set("kind", 0);
    letters.set("D", density);
    letters.set("T", time);
    letters.set("p", clamp((performance.now() - said.start) / 780));
    letters.set("S", size.left + size.width, size.height);
    letters.set("ptr", ...pointer);
    letters.set("tone", ...tone);
    gl.drawArrays(gl.POINTS, 0, said.count);
  };

  // --- the pictures: one strip of brightness ---
  const newTexture = (unit: number, filter: number) => {
    const texture = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, name, filter);
    for (const name of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, name, gl.CLAMP_TO_EDGE);
    return texture;
  };
  newTexture(1, gl.LINEAR);
  const strip = newTexture(0, gl.NEAREST);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, COLUMNS * clips.length, ROWS, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
  const stripFrame = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, stripFrame);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, strip, 0);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  const sketch = Object.assign(document.createElement("canvas"), { width: COLUMNS, height: ROWS }).getContext("2d", { willReadFrequently: true })!;
  const levels: Levels[] = clips.map(() => ({ low: 0, high: 255 }));
  const posters: (HTMLImageElement | null)[] = clips.map(() => null);
  const put = (cell: number, draw: () => void) => {
    try {
      draw();
      const picture = inkOf(sketch.getImageData(0, 0, COLUMNS, ROWS).data, lightDots);
      levels[cell] = picture.levels;
      gl.texSubImage2D(gl.TEXTURE_2D, 0, cell * COLUMNS, 0, COLUMNS, ROWS, gl.RGBA, gl.UNSIGNED_BYTE, picture.ink);
      return true;
    } catch {
      return false;
    }
  };
  /** The frame a clip is at, straight into its cell. Its poster's levels hold for all of it, so it doesn't flicker. */
  const project = (video: HTMLVideoElement, cell: number) => {
    const scale = Math.max(COLUMNS / video.videoWidth, ROWS / video.videoHeight);
    gl.useProgram(projector.program);
    gl.activeTexture(gl.TEXTURE1);
    try {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, video);
    } catch {
      return;
    } finally {
      gl.activeTexture(gl.TEXTURE0);
    }
    gl.uniform1i(gl.getUniformLocation(projector.program, "frame"), 1);
    projector.set("crop", COLUMNS / (video.videoWidth * scale), ROWS / (video.videoHeight * scale));
    projector.set("levels", levels[cell].low / 255, levels[cell].high / 255);
    projector.set("light", lightDots ? 1 : 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, mainBuffer);
    gl.disableVertexAttribArray(1);
    gl.disableVertexAttribArray(2);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 24, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, stripFrame);
    gl.viewport(cell * COLUMNS, 0, COLUMNS, ROWS);
    gl.disable(gl.BLEND);
    gl.drawArrays(gl.TRIANGLE_STRIP, QUAD, 4);
    gl.enable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.enableVertexAttribArray(1);
  };
  const putPoster = (cell: number) => {
    const poster = posters[cell];
    if (!poster || !put(cell, () => cover(sketch, poster, poster.naturalWidth, poster.naturalHeight))) put(cell, () => drawBlank(sketch));
  };
  const readColors = () => {
    const style = getComputedStyle(host);
    tone = rgb(style.color);
    paper = rgb(style.getPropertyValue("--sidebar") || "#fff");
    lightDots = tone[1] > paper[1];
    clips.forEach((_, cell) => putPoster(cell));
  };

  // --- what moves ---
  const springs: Spring[] = [];
  const spring = (x: number, k: number) => {
    const made = { x, v: 0, to: x, k };
    springs.push(made);
    return made;
  };
  const tweens = new Set<Tween>();
  const tween = (object: object, key: string, to: number, ms: number) => {
    const target = object as Record<string, number>;
    for (const other of tweens) if (other.object === target && other.key === key) tweens.delete(other);
    tweens.add({ object: target, key, from: target[key], to, start: null, seconds: ms / 1000 });
  };
  const head = { x: spring(0, 5), y: spring(0, 5) };
  const camera = { x: spring(0, 2.2), y: spring(0, 2.2) };
  const rush = spring(1, 2.6);
  const hop = spring(0, 9);
  const happy = spring(0, 11);
  const odd = spring(0, 9);
  const lean = spring(0, 3.2);
  const ballSize = spring(1, 4);
  const lift = spring(0, 3.4);
  const ball = { gathered: 0 };
  const everything = { fade: 1 };
  const pulse = ALL_RINGS.map(() => 0);
  const spin = ALL_RINGS.map((_, index) => index * 1.8);
  let pointer: [number, number] = NOWHERE;
  let mouse: [number, number] = [0, 0];
  let watched: Sheet | null = null;
  let film: { video: HTMLVideoElement; cell: number; at: number } | null = null;
  let cards: StyleCard[] | null = null;

  const sheets: Sheet[] = clips.map(({ id }, cell) => ({
    id, cell, home: (cell / clips.length) * Math.PI * 2, angle: spring(0, 2.4),
    front: spring(0, 5.2), placed: spring(0, 2.6), moved: spring(1, 2.4),
    ring: 0, ringBefore: 0, side: 1, gathered: 0, dissolved: 0, morphed: 0, fade: 1,
    at: [0, 0, 0], width: 0, yaw: 0, alpha: 1, card: null, coverCell: cell,
  }));
  const sheetOf = (clip: string) => sheets.find(({ id }) => id === clip);

  const turn = ([x, y, z]: Vec, a: number, b: number): Vec => {
    const across = x * Math.cos(a) + z * Math.sin(a);
    const depth = z * Math.cos(a) - x * Math.sin(a);
    return [across, y * Math.cos(b) - depth * Math.sin(b), y * Math.sin(b) + depth * Math.cos(b)];
  };
  /** The two directions of a ring's plane and the one out of it, as the camera sees them now. */
  const axesOf = ({ lean: base, roll }: Ring, index: number, time: number): [Vec, Vec, Vec] => {
    const i = base + Math.sin(time * 0.31 + index * 1.3) * 0.035;
    const q = roll + Math.sin(time * 0.23 + index * 2.6) * 0.045;
    const seen = ([x, y, z]: Vec) => turn([x * Math.cos(q) - y * Math.sin(q), x * Math.sin(q) + y * Math.cos(q), z], camera.x.x, camera.y.x);
    return [seen([1, 0, 0]), seen([0, Math.sin(i), Math.cos(i)]), seen([0, Math.cos(i), -Math.sin(i)])];
  };
  const onRing = (radius: number, angle: number, [a, b]: [Vec, Vec, Vec]) =>
    a.map((x, n) => radius * (Math.cos(angle) * x + Math.sin(angle) * b[n])) as Vec;

  // --- one frame ---
  let last = 0;
  /** The height of the part with the words. It grows when there is more to say, and the galaxy makes room. */
  let foot = 0;
  let begun: number | null = null;
  let density = Math.min(2, window.devicePixelRatio || 1);
  const pace = { frames: 0, seconds: 0, crawled: 0 };
  /** Fewer pixels when this computer can't keep up, and the calm version when it still only crawls after that. */
  const keepUp = (seconds: number) => {
    // The first moments load pictures, and a long gap is a tab that was away.
    if (last < 2 || seconds > 1) return;
    pace.frames++;
    pace.seconds += seconds;
    if (pace.seconds < 2.5) return;
    const rate = pace.frames / pace.seconds;
    [pace.frames, pace.seconds] = [0, 0];
    if (rate < 32 && density > 1) density = density > 1.5 ? 1.5 : 1;
    else pace.crawled = rate < 8 ? pace.crawled + 1 : 0;
    if (pace.crawled > 1) lost(true);
  };

  const draw = (now: number) => {
    if (gone) return;
    frame = requestAnimationFrame(draw);
    begun ??= now;
    const t = (now - begun) / 1000;
    keepUp(t - last);
    if (gone) return;
    const dt = Math.min(0.05, t - last);
    last = t;
    const { left, width: W, height: H } = size;
    foot = mix(size.foot, foot || size.foot, Math.exp(-dt * 5));
    const full = left + W;
    const pixels = [Math.floor(full * density), Math.floor(H * density)];
    if (canvas.width !== pixels[0] || canvas.height !== pixels[1]) [canvas.width, canvas.height] = pixels;
    const phone = W < 700;
    const B = Math.min(W * 0.4, (H - foot) * 0.62, 640);
    const F = B * 3.4;
    const ballWidth = B * 0.42;
    const centre = [left + W / 2, (H - foot) / 2 - 8];
    if (cards?.length) {
      // The mascot makes room above the finished styles.
      const top = Math.min(...cards.map(({ rect }) => rect.y));
      const width = Math.min(78, top * 0.8);
      lift.to = Math.max(width * 0.55, top / 2) - centre[1];
      ballSize.to = width / ballWidth;
    }
    camera.x.to = Math.sin(t * 0.17) * 0.13 + mouse[0] * 0.16;
    camera.y.to = Math.sin(t * 0.13) * 0.05 + mouse[1] * 0.09;
    for (const s of springs) {
      for (let half = 0; half < 2; half++) {
        const h = dt / 2;
        s.v += (s.k * s.k * (s.to - s.x) - 2 * s.k * s.v) * h;
        s.x += s.v * h;
      }
    }
    for (const w of tweens) {
      w.start ??= t;
      const progress = clamp((t - w.start) / w.seconds);
      w.object[w.key] = mix(w.from, w.to, progress);
      if (progress >= 1) tweens.delete(w);
    }
    ALL_RINGS.forEach((ring, index) => {
      spin[index] += dt * ring.speed * rush.x;
      pulse[index] *= Math.exp(-dt * 1.5);
    });
    if (film && film.video.readyState > 1 && film.video.currentTime !== film.at) {
      film.at = film.video.currentTime;
      project(film.video, film.cell);
    }

    const axes = ALL_RINGS.map((ring, index) => axesOf(ring, index, t));
    const ballX = lean.x * B * (phone ? 0.32 : 0.1);
    const ballY = lift.x + Math.sin(t * 1.2) * B * 0.012 - hop.x * B * 0.09;
    const small = B * 0.155;
    const large = Math.min(((H - foot) * 0.76) / 1.778, W * (phone ? 0.4 : 0.27));
    for (const s of sheets) {
      const waiting = onRing(CAROUSEL.radius * B, s.home + spin[WAITING], axes[WAITING]);
      const place = (ring: number) => onRing(ALL_RINGS[ring].radius * B, s.angle.x + spin[ring], axes[ring]);
      const ringed = s.moved.x > 0.999 ? place(s.ring) : place(s.ringBefore).map((x, n) => mix(x, place(s.ring)[n], s.moved.x));
      const orbit = waiting.map((x, n) => mix(x, ringed[n], s.placed.x)) as Vec;
      const z = B * 1.2;
      const ahead: Vec = [(s.side * Math.min(ballWidth * 0.5 + large * 0.5 + B * 0.13, W / 2 - large / 2 - 10) * (F - z)) / F, 0, z];
      const w = s.front.x;
      s.at = orbit.map((x, n) => mix(x, ahead[n], w)) as Vec;
      s.width = small * Math.pow((large * (F - z)) / F / small, w);
      s.yaw = mix((-orbit[0] / B) * 0.75, -s.side * 0.16 + Math.sin(t * 0.9) * 0.07, w);
      s.alpha = mix(mix(0.26, 1, smooth(clamp((orbit[2] / B + 0.95) / 1.35))), 1, clamp(w * 1.4));
    }
    if (watched) {
      const s = F / (F - watched.at[2]);
      head.x.to = clamp(((watched.at[0] * s - ballX) / B) * 0.95, -0.62, 0.62);
      head.y.to = clamp(((ballY - watched.at[1] * s) / B) * 0.5, -0.3, 0.3);
    } else {
      head.x.to = mouse[0] * 0.4;
      head.y.to = -mouse[1] * 0.25;
    }

    bindDots();
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    u("D", density); u("S", full, H); u("edge", left, H - foot); u("paper", ...paper); u("tone", ...tone); u("night", lightDots ? 1 : 0);
    u("O", centre[0], centre[1]); u("T", t); u("F", F); u("B", B); u("ptr", ...pointer); u("cells", clips.length);
    u("U0", ...axes[WAITING][0]); u("V0", ...axes[WAITING][1]);

    const set = (s: Sheet) => {
      const [across, along, out] = axes[s.ring];
      u("P", ...s.at); u("Z", s.width, s.width * 1.778); u("yaw", s.yaw); u("bend", ((1 - s.front.x) * 0.9) / B);
      u("g", s.gathered); u("d", s.dissolved); u("cell", s.cell); u("cover", s.coverCell); u("pulse", pulse[s.ring]); u("e", s.morphed);
      u("A", s.alpha * s.fade * everything.fade); u("U", ...across); u("V", ...along); u("N", ...out);
      u("G", ALL_RINGS[s.ring].radius * B, s.angle.x + spin[s.ring]);
      if (s.card) {
        const { x, y, width, height } = s.card.rect;
        u("X", left + x + width / 2, y + height / 2, width, height);
      }
    };
    const points = (from: number, count: number, side: number) => {
      u("kind", 0); u("side", side);
      gl.drawArrays(gl.POINTS, from, count);
    };
    const sheet = (s: Sheet) => {
      set(s);
      if (s.gathered > 0.9 && !s.morphed) {
        u("kind", 1); u("side", 0); u("A", clamp(s.gathered * 10 - 9) * s.fade * everything.fade);
        gl.drawArrays(gl.TRIANGLE_STRIP, QUAD, 4);
        u("A", s.alpha * s.fade * everything.fade);
      }
      points(0, s.dissolved < 1 || s.morphed ? DOTS : HALF, 0);
    };
    const dust = (side: number) => {
      for (const s of sheets) {
        if (s.dissolved < 1 || s.morphed || !s.fade) continue;
        set(s);
        points(HALF, HALF, side);
      }
    };
    u("e", 0);
    if (everything.fade === 1) {
      u("kind", 4); u("side", 0); u("A", 1);
      gl.drawArrays(gl.POINTS, DOTS + BALL, STARS);
    }
    const order = sheets.filter((s) => s.fade * everything.fade > 0).sort((a, b) => a.at[2] - b.at[2]);
    dust(-1);
    order.filter((s) => s.at[2] < 0).forEach(sheet);
    const wide = ballWidth * ballSize.x;
    u("side", 0); u("P", ballX, ballY, 0); u("Z", wide, wide * 0.934); u("A", 1); u("e", 0);
    if (ball.gathered > 0.95) {
      u("kind", 3);
      gl.drawArrays(gl.TRIANGLE_STRIP, QUAD, 4);
    }
    u("kind", 2); u("g", ball.gathered); u("head", head.x.x, head.y.x); u("happy", clamp(happy.x)); u("odd", clamp(odd.x));
    u("shut", happy.x > 0.4 || t % 3.9 >= 0.14 ? 0 : 1);
    gl.drawArrays(gl.POINTS, DOTS, BALL);
    dust(1);
    order.filter((s) => s.at[2] >= 0).forEach(sheet);
    drawWords(t, density);
  };

  // --- what the show asks for ---
  /** Every clip's place on its ring, worked out again. */
  const groups = new Map<string, number>();
  const spread = (jump?: Sheet) => {
    for (const [clip, angle] of spreadOnRings(groups)) {
      const s = sheetOf(clip);
      if (!s) continue;
      s.angle.to = angle;
      if (s === jump) [s.angle.x, s.angle.v] = [angle, 0];
    }
  };
  const place = (s: Sheet, group: number | null, away: boolean) => {
    if (group === null) groups.delete(s.id);
    else groups.set(s.id, group);
    const ring = group === null ? DRIFTING : ringOf(group);
    const stays = group === null && !away;
    const wasPlaced = s.placed.to === 1;
    const move = () => {
      if (!stays && ring !== s.ring) {
        s.ringBefore = wasPlaced ? s.ring : ring;
        s.ring = ring;
        [s.moved.x, s.moved.v] = [wasPlaced ? 0 : 1, 0];
      }
      s.front.to = 0;
      s.placed.to = stays ? 0 : 1;
      spread(wasPlaced ? undefined : s);
    };
    return { stays, wasPlaced, move, dissolve: (ms: number) => tween(s, "dissolved", stays ? 0 : 1, ms) };
  };
  const stopFilm = () => {
    if (!film) return;
    const { video, cell } = film;
    film = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    putPoster(cell);
  };
  const jump = () => {
    hop.to = 1;
    later(190, () => { hop.to = 0; });
  };

  const stage: Stage = {
    animated: true,
    enter(settled) {
      for (const { clip, group, mood } of settled) {
        const s = sheetOf(clip);
        if (!s) continue;
        const away = group === null && mood === "odd";
        const { stays, move } = place(s, group, away);
        move();
        [s.placed.x, s.dissolved, s.fade] = [stays ? 0 : 1, stays ? 0 : 1, away ? 0 : 1];
      }
      tween(ball, "gathered", 1, 1500);
      sheets.forEach((s, index) => {
        const gather = () => later(settled.length ? 120 : 350 + index * 55, () => tween(s, "gathered", 1, 1500));
        const { poster } = clips[index];
        if (!poster) return gather();
        const image = new Image();
        image.onload = image.onerror = () => {
          if (gone) return;
          posters[index] = image.naturalWidth ? image : null;
          putPoster(index);
          gather();
        };
        image.src = poster;
      });
      frame = requestAnimationFrame(draw);
    },
    write: (text) => write(text),
    look(clip) {
      if (watched) watched.front.to = 0;
      stopFilm();
      const s = clip === null ? undefined : sheetOf(clip);
      watched = s ?? null;
      if (!s) {
        lean.to = 0;
        return;
      }
      s.side = s.at[0] < 0 ? -1 : 1;
      s.front.to = 1;
      s.fade = 1;
      lean.to = -s.side;
      const { video: source } = clips[s.cell];
      const saving = (navigator as { connection?: { saveData?: boolean } }).connection?.saveData;
      // Only a clip that stays in front plays: a quick succession of them doesn't start a download each.
      if (source && !saving) later(900, () => {
        if (watched !== s || film || s.front.to !== 1) return;
        const video = Object.assign(document.createElement("video"), { muted: true, playsInline: true, loop: true, preload: "auto", src: source });
        film = { video, cell: s.cell, at: -1 };
        video.play().catch(() => {});
      });
    },
    settle(clip, group, mood) {
      const s = sheetOf(clip);
      if (!s) return;
      const away = group === null && mood === "odd";
      const { stays, wasPlaced, move, dissolve } = place(s, group, away);
      if (wasPlaced && s.dissolved > 0) {
        // It turned out to belong somewhere else: the dust comes back, and spreads on the other ring.
        tween(s, "fade", 1, 400);
        tween(s, "dissolved", 0, 900);
        later(950, () => {
          move();
          if (away) tween(s, "fade", 0, 1100);
          else if (!stays) later(700, () => dissolve(1800));
        });
        return;
      }
      if (!stays) dissolve(2100);
      if (mood === "found") {
        pulse[s.ring] = pulse[ringOf(group ?? 0)] = 1.3;
        rush.to = 2.6;
        jump();
        later(700, () => { rush.to = 1; });
      }
      if (away) later(1000, () => tween(s, "fade", 0, 1100));
      later(mood === "found" ? 420 : 60, () => {
        if (film?.cell === s.cell) stopFilm();
        move();
      });
    },
    release(clip) {
      const s = sheetOf(clip);
      if (!s) return;
      groups.delete(clip);
      s.placed.to = 0;
      tween(s, "dissolved", 0, 900);
      tween(s, "fade", 1, 600);
      spread();
    },
    face(mood: ShowMood) {
      happy.to = mood === "found" ? 1 : 0;
      odd.to = mood === "odd" || mood === "sad" ? 1 : 0;
      if (mood === "found" && cards) jump();
    },
    glance() {
      const before = watched;
      const others = sheets.filter((s) => s !== before && s.fade > 0);
      if (!others.length) return;
      const other = others[Math.floor(Math.random() * others.length)];
      watched = other;
      later(1300, () => { if (watched === other) watched = before; });
    },
    rush() {
      rush.to = 3.4;
      pulse.fill(1.2);
    },
    morph(next) {
      cards = next;
      next.forEach((card, index) => {
        for (const clip of card.clips) {
          const s = sheetOf(clip);
          if (!s) continue;
          s.card = card;
          s.coverCell = sheetOf(card.cover)?.cell ?? s.cell;
          later(index * 180, () => tween(s, "morphed", 1, 1700));
        }
      });
      for (const s of sheets) if (!s.card) tween(s, "fade", 0, 600);
    },
    clear() {
      tween(everything, "fade", 0, 700);
      later(720, () => { rush.to = 1; });
    },
    dispose() {
      if (gone) return;
      gone = true;
      cancelAnimationFrame(frame);
      timers.forEach((timer) => window.clearTimeout(timer));
      observer.disconnect();
      theme.disconnect();
      host.removeEventListener("pointermove", onMove);
      host.removeEventListener("pointerleave", onLeave);
      canvas.removeEventListener("webglcontextlost", onContextLost);
      film?.video.pause();
      film?.video.removeAttribute("src");
      film?.video.load();
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      canvas.remove();
    },
  };
  const lost = (tooSlow: boolean) => {
    stage.dispose();
    onLost(tooSlow);
  };

  const onMove = (event: PointerEvent) => {
    const outer = host.getBoundingClientRect();
    pointer = [event.clientX - outer.left + size.left, event.clientY - outer.top];
    mouse = [((event.clientX - outer.left) / outer.width) * 2 - 1, (pointer[1] / outer.height) * 2 - 1];
  };
  const onLeave = () => { pointer = NOWHERE; mouse = [0, 0]; };
  const onContextLost = (event: Event) => { event.preventDefault(); lost(false); };
  host.addEventListener("pointermove", onMove);
  host.addEventListener("pointerleave", onLeave);
  canvas.addEventListener("webglcontextlost", onContextLost);
  const observer = new ResizeObserver(measure);
  observer.observe(host);
  observer.observe(box);
  const theme = new MutationObserver(readColors);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

  host.prepend(canvas);
  measure();
  readColors();
  // The first sentence may be set before its font is there.
  void document.fonts?.load(`600 40px ${fontFamily}`).then(() => { if (!gone && said.text) write(said.text, true); }).catch(() => {});
  return stage;
}
