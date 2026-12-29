/**
 * Runs in the page. Wrapped by runtimeSource(), which passes the table of default lengths.
 *
 * Every frame is a pure function of its time: animations are created stopped and only ever get a currentTime, and the
 * few things CSS can't animate (counting, typing, class switches) are plain functions of the same time.
 */
(function (/** @type {{ in: Record<string, number>, out: Record<string, number>, loop: Record<string, number>, stagger: Record<string, number>, keyframes: number, count: number, tween: number, layerFade: number }} */ MS) {
  /** @typedef {{ code: string, severity: "error" | "warning", layer: string, message: string, fix: string }} RuntimeProblem */
  /** @typedef {{ el: Element, from: number, to: number }} Span  while an element moves too much to be judged */
  /** @typedef {{ animation: Animation, from: number, delay: number, to: number, end: number, constant: boolean, now: number | null }} Motion  it changes the element from `from` until just before `to` */
  /** @typedef {(ms: number) => { changed: boolean, next: number }} Tick */
  /**
   * @typedef {object} Layer
   * @property {HTMLElement} host
   * @property {ShadowRoot} root
   * @property {string} id
   * @property {number} start
   * @property {number} end
   * @property {Motion[]} motions
   * @property {Tick[]} ticks
   * @property {boolean} hasCss  its CSS may start animations of its own
   * @property {boolean} conditionalCss  seeking CSS can itself start or stop other animations
   * @property {boolean} cssDirty  a change to the layer may have started or stopped CSS animations
   * @property {Set<Animation>} css  those animations, as far as they are known
   * @property {Set<string>} ownCss  the CSS animations that run without any `on` class
   * @property {Span[]} moving
   * @property {RuntimeProblem[]} problems
   */

  const MIN_FONT = 28;
  const motionScale = Number(document.body.dataset.motion) || 1;
  /** A calmer theme is slower and also bounces less. */
  const bounce = Math.min(1.15, Math.max(0, 1 - 2 * (motionScale - 1)));

  // ───────────────────────────── Movement ─────────────────────────────

  const easeOut = (/** @type {number} */ p) => 1 - (1 - p) ** 4;
  const easeInOut = (/** @type {number} */ p) => (p < 0.5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2);
  /** @type {Record<string, (p: number) => number>} */
  const EASE = {
    linear: (p) => p,
    out: easeOut,
    inout: easeInOut,
    back: (p) => spring(p, 1.6, 5.5),
  };

  /**
   * Goes from 0 to 1, overshoots and settles. More swings mean more wobble, more damping an earlier rest.
   * @param {number} p @param {number} swings @param {number} damping
   */
  function spring(p, swings, damping) {
    if (p <= 0) return 0;
    if (p >= 1) return 1;
    const value = 1 - Math.exp(-damping * p) * Math.cos(swings * Math.PI * p);
    return p * swings < 0.5 ? value : 1 + (value - 1) * bounce;
  }
  /** A hit that rings out: 1 at the impact, then back and forth to 0. @param {number} p */
  const ring = (p) => (p >= 1 ? 0 : Math.exp(-5.5 * p) * Math.cos(3.2 * Math.PI * p) * (1 - p) * Math.max(0.35, bounce));

  /**
   * What a moment of a movement looks like. x, y in px, dy in percent of the element's height, r and skew in degrees.
   * @typedef {{ x?: number, y?: number, dy?: number, r?: number, skew?: number, sx?: number, sy?: number }} Pose
   */

  /** Stretches one way as much as it squashes the other. @param {number} amount @returns {Pose} */
  const squash = (amount) => ({ sx: 1 + amount, sy: 1 - amount * 1.15 });

  /** Entrances: pose by progress. They all end in the resting pose. @type {Record<string, (p: number) => Pose>} */
  const ENTER = {
    // The height runs ahead of the width, which reads as a soft body being inflated.
    pop: (p) => ({ sx: 0.3 + 0.7 * spring(p - 0.05, 2.5, 6), sy: 0.3 + 0.7 * spring(p, 2.7, 6), r: -7 * (1 - spring(p, 2, 6)) }),
    // Falls towards the viewer, faster and faster, then the hit flattens it.
    slam: (p) => {
      const q = p / 0.36;
      if (q < 1) return { sx: 1 + 1.5 * (1 - q * q), sy: 1 + 1.5 * (1 - q * q), r: -6 * (1 - q * q) };
      return { ...squash(0.17 * ring((p - 0.36) / 0.64)), r: 1.4 * ring((p - 0.36) / 0.64 + 0.12) };
    },
    // Lands on its bottom edge: dy keeps that edge still while the height changes.
    drop: (p) => {
      const q = p / 0.4;
      if (q < 1) return { y: -640 * (1 - q * q), sx: 1 - 0.07 * q, sy: 1 + 0.14 * q };
      const s = squash(0.2 * ring((p - 0.4) / 0.6));
      return { ...s, dy: (1 - (s.sy ?? 1)) * 50 };
    },
    rise: (p) => ({ y: 120 * (1 - spring(p, 2.1, 5.6)), sy: 1 + 0.16 * (1 - spring(p, 2.4, 7)) }),
    left: (p) => slide(p, -1),
    right: (p) => slide(p, 1),
    zoom: (p) => ({ sx: 0.7 + 0.3 * easeOut(p), sy: 0.7 + 0.3 * easeOut(p) }),
    blur: (p) => ({ sx: 1.1 - 0.1 * easeOut(p), sy: 1.1 - 0.1 * easeOut(p) }),
  };
  /** Leans back while it is fast and tips over when it brakes. @param {number} p @param {number} side @returns {Pose} */
  const slide = (p, side) => ({
    x: side * 820 * (1 - spring(p, 1.9, 6)),
    skew: -side * 16 * Math.exp(-4.5 * p) * Math.cos(3 * Math.PI * p) * (1 - p),
  });
  /** Share of the entrance after which the element is fully opaque. @type {Record<string, number>} */
  const OPAQUE = { pop: 0.12, slam: 0.22, drop: 0.12, rise: 0.4, left: 0.15, right: 0.15, zoom: 0.5, blur: 0.8, fade: 1 };

  /** Exits. The first move goes the wrong way for a moment: that is what makes them read as intended. @type {Record<string, (p: number) => Pose>} */
  const EXIT = {
    fall: (p) => ({ y: 620 * p ** 3 - 34 * Math.sin(Math.PI * p), r: 9 * p * p }),
    rise: (p) => ({ y: -260 * p ** 3 + 26 * Math.sin(Math.PI * p) }),
    zoom: (p) => ({ sx: 1 + 0.12 * Math.sin(Math.PI * p) - 0.55 * p ** 3, sy: 1 + 0.12 * Math.sin(Math.PI * p) - 0.55 * p ** 3 }),
    left: (p) => ({ x: -1000 * p ** 3 + 50 * Math.sin(Math.PI * p), skew: -12 * p * p }),
    right: (p) => ({ x: 1000 * p ** 3 - 50 * Math.sin(Math.PI * p), skew: 12 * p * p }),
  };

  /** Loops start and end in the resting pose. @type {Record<string, (p: number) => Pose>} */
  const LOOP = {
    float: (p) => ({ y: -13 * Math.sin(2 * Math.PI * p), r: 0.9 * Math.sin(2 * Math.PI * p) * Math.cos(2 * Math.PI * p) }),
    pulse: (p) => ({ sx: 1 + 0.065 * Math.sin(Math.PI * p) ** 2, sy: 1 + 0.065 * Math.sin(Math.PI * p) ** 2 }),
    shake: (p) => ({ x: 7 * Math.sin(4 * Math.PI * p), y: 4 * Math.sin(6 * Math.PI * p), r: 1.1 * Math.sin(2 * Math.PI * p) }),
    spin: (p) => ({ r: 360 * p }),
    wiggle: (p) => ({ r: 4.5 * Math.sin(2 * Math.PI * p) }),
  };

  /** @param {Pose} pose */
  const toTransform = ({ x = 0, y = 0, dy = 0, r = 0, skew = 0, sx = 1, sy = 1 }) =>
    `translate(${x.toFixed(2)}px, calc(${y.toFixed(2)}px + ${dy.toFixed(3)}%)) rotate(${r.toFixed(3)}deg) skewX(${skew.toFixed(3)}deg) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;

  /** @param {(p: number) => Pose} pose @param {number} steps */
  const poses = (pose, steps) => Array.from({ length: steps + 1 }, (_, i) => ({ transform: toTransform(pose(i / steps)) }));

  /**
   * "add" puts the movement on top of the transform or filter the template already gave the element, and on top of the
   * element's other movements.
   * @param {Layer} layer @param {Element} el @param {Keyframe[]} frames @param {KeyframeEffectOptions} timing @param {boolean} [constant]
   */
  function animate(layer, el, frames, timing, constant = false) {
    const animation = new Animation(new KeyframeEffect(el, frames, timing));
    const { delay = 0, duration = 0, iterations = 1, fill } = timing;
    const end = delay + Number(duration) * iterations;
    layer.motions.push({ animation, from: fill === "backwards" ? 0 : delay, delay, to: fill === "forwards" ? Infinity : end, end, constant, now: null });
  }

  /** Milliseconds, a frame at 30 fps. */
  const HEAD = 34;

  const OPEN = "inset(-60px -60px -60px -60px)";

  /** @param {Layer} layer @param {Element} el @param {string} name @param {number} at @param {number | undefined} dur */
  function enter(layer, el, name, at, dur) {
    if (at > 0) animate(layer, el, [{ visibility: "hidden" }, { visibility: "hidden" }], { duration: at }, true);
    if (name === "type") return; // a tick, see typing()

    if (!(name in MS.in)) {
      const length = dur ?? MS.keyframes * motionScale;
      const own = getComputedStyle(el);
      const animation = `${CSS.escape(name)} ${length}ms ${at}ms ease both`;
      /** @type {HTMLElement} */ (el).style.animation = own.animationName === "none" ? animation : `${own.animation}, ${animation}`;
      layer.hasCss = true;
      layer.moving.push({ el, from: at, to: at + length });
      return;
    }

    const length = dur ?? (MS.in[name] ?? 0) * motionScale;
    layer.moving.push({ el, from: at, to: at + length * 0.6 });
    const shapes = name === "draw" ? strokes(el) : [];
    for (const shape of shapes) {
      const total = shape.hasAttribute("pathLength") ? Number(shape.getAttribute("pathLength")) : shape.getTotalLength();
      const strokeDasharray = `${total} ${total}`;
      animate(layer, shape, [{ strokeDasharray, strokeDashoffset: `${total}` }, { strokeDasharray, strokeDashoffset: "0" }], { duration: length, delay: at, fill: "backwards", easing: "cubic-bezier(.6,0,.2,1)" });
    }
    if (shapes.length) return;

    // Backwards only: once an entrance is over, the element is exactly what the template says.
    const timing = /** @type {const} */ ({ duration: length, delay: at, fill: "backwards" });
    const pose = ENTER[name];
    if (pose) animate(layer, el, poses(pose, 36), { ...timing, composite: "add" });
    if (name === "wipe") animate(layer, el, [{ clipPath: "inset(-60px 100% -60px -60px)" }, { clipPath: OPEN }], { ...timing, easing: "cubic-bezier(.65,0,.15,1)" });
    else animate(layer, el, [{ opacity: 0, offset: 0 }], { ...timing, duration: length * (OPAQUE[name] ?? 1), easing: "ease-out" });
    if (name === "blur") animate(layer, el, [{ filter: "blur(28px)" }, { filter: "blur(0px)" }], { ...timing, composite: "add", easing: "cubic-bezier(.2,.7,.2,1)" });
  }

  /** @param {Element} el @returns {SVGGeometryElement[]} */
  const strokes = (el) => [el, ...el.querySelectorAll("*")].filter((e) => e instanceof SVGGeometryElement);

  /** @param {Layer} layer @param {Element} el @param {string | undefined} name @param {number} until */
  function leave(layer, el, name, until) {
    if (name) {
      const length = (MS.out[name] ?? 0) * motionScale;
      const from = Math.max(0, until - length);
      const timing = /** @type {const} */ ({ duration: length, delay: from, fill: "forwards" });
      layer.moving.push({ el, from, to: until });
      if (name === "wipe") animate(layer, el, [{ clipPath: OPEN }, { clipPath: "inset(-60px -60px -60px 100%)" }], { ...timing, easing: "cubic-bezier(.65,0,.15,1)" });
      else {
        const late = name === "fade" ? 0 : 0.45;
        animate(layer, el, [{ opacity: 0, offset: 1 }], { ...timing, duration: length * (1 - late), delay: from + length * late });
        const pose = EXIT[name];
        if (pose) animate(layer, el, poses(pose, 20), { ...timing, composite: "add" });
      }
    }
    if (until < layer.end - layer.start) animate(layer, el, [{ visibility: "hidden" }, { visibility: "hidden" }], { duration: 1, delay: until, fill: "forwards" }, true);
  }

  // ───────────────────────────── Text ─────────────────────────────

  const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" });
  const wordBreaks = new Intl.Segmenter(undefined, { granularity: "word" });
  /** Scripts whose letters join or change shape next to each other, so they can't be cut into boxes. */
  const JOINED = /[\p{Script=Arabic}\p{Script=Syriac}\p{Script=Mongolian}\p{Script=Nko}\p{Script=Devanagari}\p{Script=Bengali}\p{Script=Gurmukhi}\p{Script=Gujarati}\p{Script=Oriya}\p{Script=Tamil}\p{Script=Telugu}\p{Script=Kannada}\p{Script=Malayalam}\p{Script=Sinhala}\p{Script=Khmer}\p{Script=Myanmar}\p{Script=Tibetan}]/u;
  /** Scripts written without spaces. */
  const UNSPACED = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/u;
  const RTL = /[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}]/u;
  const LETTER = /\p{L}/u;

  /** @param {Node} el @returns {Text[]} */
  function textNodes(el) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const list = [];
    while (walker.nextNode()) if (walker.currentNode.nodeValue?.trim()) list.push(/** @type {Text} */ (walker.currentNode));
    return list;
  }

  /** @param {string} text */
  const isRtl = (text) => RTL.test([...text].find((c) => LETTER.test(c)) ?? "");

  /**
   * Text cut into words and the spaces between them. A run of words that reads against the direction of the whole text
   * stays in one piece, because boxes are placed in the direction of the text and would come out in reverse.
   * @param {string} text
   */
  function words(text) {
    const rtl = isRtl(text);
    /** @type {string[]} */
    const pieces = [];
    let against = false;
    for (const token of text.split(/(\s+)/).filter(Boolean)) {
      if (!token.trim()) pieces.push(token);
      else {
        const opposite = LETTER.test(token) && isRtl(token) !== rtl;
        if (opposite && against) pieces.push((pieces.splice(-2).join("")) + token);
        else if (UNSPACED.test(token)) pieces.push(...glueMarks([...wordBreaks.segment(token)].map((s) => s.segment)));
        else pieces.push(token);
        against = opposite;
      }
    }
    return pieces;
  }
  /** Keeps punctuation with the word before it. @param {string[]} segments */
  const glueMarks = (segments) =>
    segments.reduce((/** @type {string[]} */ out, s) => (out.length && !/[\p{L}\p{N}]/u.test(s) ? [...out.slice(0, -1), out.at(-1) + s] : [...out, s]), []);

  /** @param {string} text */
  function box(text) {
    const span = document.createElement("span");
    span.style.display = "inline-block";
    span.textContent = text;
    return span;
  }

  /** Puts every word or letter in a box of its own that can move. @param {HTMLElement} el @param {string} mode */
  function split(el, mode) {
    /** @type {HTMLElement[]} */
    const parts = [];
    for (const node of textNodes(el)) {
      const line = document.createElement("span");
      if (isRtl(node.data)) line.style.cssText = "direction:rtl;unicode-bidi:isolate";
      for (const piece of words(node.data)) {
        if (!piece.trim()) line.append(piece);
        else if (mode !== "letters" || JOINED.test(piece)) parts.push(line.appendChild(box(piece)));
        else {
          const word = line.appendChild(box("")); // so that a line never breaks inside a word
          word.style.cssText += `white-space:pre;direction:${isRtl(piece) ? "rtl" : "ltr"}`;
          for (const { segment } of graphemes.segment(piece)) parts.push(word.appendChild(box(segment)));
        }
      }
      node.replaceWith(line);
    }
    return parts;
  }

  /**
   * Shows the text letter by letter. What is still to come stays in the page, invisible, so lines don't jump.
   * @param {HTMLElement} el @param {number} at @param {number} dur
   */
  function typing(el, at, dur) {
    let total = 0;
    const runs = textNodes(el).map((node) => {
      const letters = [...graphemes.segment(node.data)].map((s) => s.segment);
      const rest = document.createElement("span");
      rest.style.visibility = "hidden";
      node.after(rest);
      total += letters.length;
      return { node, rest, letters, first: total - letters.length, shown: -1 };
    });
    return (/** @type {number} */ ms) => {
      const typed = Math.min(total, Math.floor(((ms - at) / dur) * total) + 1);
      let changed = false;
      for (const run of runs) {
        const shown = Math.min(run.letters.length, Math.max(0, typed - run.first));
        if (shown === run.shown) continue;
        changed = true;
        run.shown = shown;
        run.node.data = run.letters.slice(0, shown).join("");
        run.rest.textContent = run.letters.slice(shown).join("");
      }
      return { changed, next: ms < at ? at : ms < at + dur ? ms : Infinity };
    };
  }

  /**
   * Counts the first number of the text. It keeps the number's own separators: "$150,000", "1,50,000", "12,5 %".
   * @param {HTMLElement} el @param {number} from @param {number} at @param {number} dur @param {(p: number) => number} ease
   */
  function counting(el, from, at, dur, ease) {
    const node = textNodes(el).find((n) => /\d/.test(n.data));
    if (!node) return undefined;
    const original = node.data;
    const [text] = /** @type {RegExpMatchArray} */ (original.match(/\d(?:[\d.,'’\u00a0\u202f]*\d)?/));
    // The last separator marks decimals unless it repeats or three digits follow it: "1.5" and "12,50", not "1,500".
    const last = text.match(/([.,])(\d+)$/);
    const decimals = last && last[2]?.length !== 3 && text.split(last[1] ?? "").length === 2 ? (last[2]?.length ?? 0) : 0;
    const whole = decimals ? text.slice(0, -decimals - 1) : text;
    const mark = decimals ? text.at(-decimals - 1) : "";
    const target = Number(whole.replace(/\D/g, "") + (decimals ? "." + text.slice(-decimals) : ""));
    const separators = [...whole].reverse();

    /** @param {number} value */
    const format = (value) => {
      const [int = "0", fraction] = value.toFixed(decimals).split(".");
      const digits = [...int].reverse();
      let out = "";
      for (let i = 0; digits.length; i++) out = (i < separators.length && /\D/.test(separators[i] ?? "") ? separators[i] : digits.shift()) + out;
      return fraction ? out + mark + fraction : out;
    };

    el.style.fontVariantNumeric = "tabular-nums";
    if (getComputedStyle(el).display === "inline") el.style.display = "inline-block";
    el.style.minWidth = `${el.offsetWidth}px`;
    return (/** @type {number} */ ms) => {
      const p = Math.min(1, Math.max(0, (ms - at) / dur));
      const next = p === 1 ? original : original.replace(text, () => format(from + (target - from) * Math.min(1, ease(p))));
      const changed = node.data !== next;
      if (changed) node.data = next;
      return { changed, next: ms < at ? at : ms < at + dur ? ms : Infinity };
    };
  }

  /**
   * Shrinks the text until it needs at most `lines` lines and nothing sticks out, not even into the padding or
   * above and below the layer. False when even the floor is too big.
   * @param {HTMLElement} el @param {number} lines @param {number} tallest
   */
  function fit(el, lines, tallest) {
    if (getComputedStyle(el).display === "inline") el.style.display = "inline-block";
    // The widest the text can get here, whatever limits it: a parent, a neighbour in a row, its own max-width.
    const wrapped = el.style.overflowWrap;
    el.style.overflowWrap = "anywhere";
    const width = el.offsetWidth;
    el.style.overflowWrap = wrapped;
    if (lines === 1) el.style.whiteSpace = "nowrap";

    /** The width of the text in one line, or of its longest word, with everything around it. */
    const needed = () => {
      const { width, maxWidth, flex } = el.style;
      Object.assign(el.style, { width: lines === 1 ? "max-content" : "min-content", maxWidth: "none", flex: "none" });
      const wide = el.offsetWidth;
      Object.assign(el.style, { width, maxWidth, flex });
      return wide;
    };
    const base = parseFloat(getComputedStyle(el).fontSize);
    const fits = (/** @type {number} */ size) => {
      el.style.fontSize = `${size}px`;
      if (needed() > width + 1 || (lines > 1 && el.offsetHeight > tallest + 1)) return false;
      const style = getComputedStyle(el);
      const lineHeight = parseFloat(style.lineHeight) || size * 1.2;
      const height = el.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      return lines === 1 || Math.round(height / lineHeight) <= lines;
    };
    if (!fits(base)) {
      const low = Math.min(MIN_FONT, base);
      if (!fits(low)) {
        el.style.whiteSpace = "";
        return false;
      }
      el.style.fontSize = `${closest(fits, low, base)}px`;
    }
    // A box around wrapped text stays as wide as it could have been. One that can be seen closes up around the lines.
    if (lines > 1 && getComputedStyle(el).backgroundColor !== "rgba(0, 0, 0, 0)") {
      const height = el.offsetHeight, full = el.offsetWidth + 1; // it is rounded, and must not break the line
      const wide = closest((w) => (el.style.width = `${w}px`, el.offsetHeight <= height), full, needed());
      el.style.width = `${wide}px`;
    }
    return true;
  }

  /** The value closest to `wanted` that still passes, when `good` does. @param {(value: number) => boolean} passes @param {number} good @param {number} wanted */
  function closest(passes, good, wanted) {
    while (Math.abs(wanted - good) > 0.5) {
      const middle = (good + wanted) / 2;
      if (passes(middle)) good = middle;
      else wanted = middle;
    }
    return good;
  }

  // ───────────────────────────── Layers ─────────────────────────────

  /** @type {Layer[]} */
  const layers = [...document.querySelectorAll("fleece-layer")].map((node) => {
    const host = /** @type {HTMLElement} */ (node);
    const root = /** @type {ShadowRoot} */ (host.shadowRoot);
    const { id = "", start, end } = host.dataset;
    const css = [...root.querySelectorAll("style")].at(-1)?.textContent ?? "";
    const hasCss = /animation/i.test(css) || !!root.querySelector('[style*="animation" i]');
    // Chrome omits custom properties from getKeyframes(). They can supply display via var().
    const conditionalCss = /@container\b|--[\w-]+\s*:/i.test(css);
    return { host, root, id, start: Number(start), end: Number(end), motions: [], ticks: [], hasCss, conditionalCss, cssDirty: hasCss, css: new Set(), ownCss: new Set(), moving: [], problems: [] };
  });

  /** @param {Animation} a */
  const cssKey = (a) => {
    const effect = /** @type {KeyframeEffect} */ (a.effect);
    return { target: /** @type {Element} */ (effect.target), key: `${/** @type {CSSAnimation} */ (a).animationName}${effect.pseudoElement ?? ""}` };
  };
  /** @type {WeakMap<Element, number>} */
  const numbers = new WeakMap();
  let lastNumber = 0;
  /** @param {Element} el */
  const numberOf = (el) => numbers.get(el) ?? (numbers.set(el, ++lastNumber), lastNumber);

  /** @param {Layer} layer */
  function prepare(layer) {
    const { root, host } = layer;
    const life = layer.end - layer.start;
    // An entrance shows nothing on its very first frame. Captions replace each other back to back, so there the gap
    // would be a blink at every change: they begin one frame into their entrance.
    const begin = (/** @type {number} */ at) => (host.dataset.kind === "caption" && at < HEAD ? at - HEAD : at);
    host.style.display = "flex";

    /** @type {Map<Element, HTMLElement[]>} */
    const parts = new Map();
    for (const el of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll("[data-split]")))
      if (el.dataset.in !== "type" && el.dataset.count === undefined) parts.set(el, split(el, el.dataset.split ?? "words"));

    for (const el of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll("[data-fit]")))
      if (!fit(el, Number(el.dataset.fit) || 1, host.clientHeight))
        layer.problems.push(problem(layer, "text-too-long", "warning", `${quote(el)} does not fit, even at ${MIN_FONT} px.`, "Shorten this text, or give it more lines or a wider place."));

    for (const node of root.querySelectorAll("*")) {
      const el = /** @type {HTMLElement} */ (node);
      const data = el.dataset;
      const at = Number(data.at ?? 0);
      const dur = data.dur === undefined ? undefined : Math.max(1, Number(data.dur));
      let entered = at;

      if (data.in) {
        const targets = parts.get(el) ?? [el];
        const stagger = Number(data.stagger ?? MS.stagger[data.split ?? "words"]);
        targets.forEach((part, i) => enter(layer, part, data.in ?? "", begin(at + i * stagger), dur));
        const length = dur ?? (MS.in[data.in] ?? MS.keyframes) * motionScale;
        entered = at + length + (targets.length - 1) * stagger;
        if (data.in === "type") {
          layer.ticks.push(typing(el, at, length));
          layer.moving.push({ el, from: at, to: at + length });
        }
      }
      const loop = LOOP[data.loop ?? ""];
      if (loop && data.loop)
        animate(layer, el, poses(loop, 32), { duration: (MS.loop[data.loop] ?? 1000) * motionScale, delay: entered, iterations: Infinity, composite: "add" });
      if (data.out || data.until !== undefined) leave(layer, el, data.out, Number(data.until ?? life));

      if (data.on !== undefined) {
        const on = Number(data.on);
        const off = Number(data.off ?? Infinity);
        layer.ticks.push((ms) => {
          const active = ms >= on && ms < off;
          const changed = el.classList.contains("on") !== active;
          if (changed) el.classList.toggle("on");
          return { changed, next: ms < on ? on : ms < off ? off : Infinity };
        });
      }
      const ease = EASE[data.ease ?? "out"] ?? easeOut;
      if (data.count !== undefined) {
        const tick = counting(el, Number(data.countFrom ?? 0), at, dur ?? MS.count, ease);
        if (tick) layer.ticks.push(tick);
      }
      if (data.tween) {
        const [name = "", from, to] = data.tween.trim().split(/\s+/);
        const tweenDur = dur ?? MS.tween;
        layer.ticks.push((ms) => {
          const p = Math.min(1, Math.max(0, (ms - at) / tweenDur));
          const value = String(+(Number(from) + (Number(to) - Number(from)) * ease(p)).toFixed(5));
          const changed = el.style.getPropertyValue(name) !== value;
          if (changed) el.style.setProperty(name, value);
          return { changed, next: ms < at ? at : ms < at + tweenDur ? ms : Infinity };
        });
      }
    }

    // For the same reason captions have no fade at the end.
    if (host.dataset.kind !== "caption")
      animate(layer, host, [{ opacity: 1 }, { opacity: 0 }], { duration: MS.layerFade, delay: Math.max(0, life - MS.layerFade), fill: "forwards" });

    if (layer.hasCss) {
      for (const a of cssAnimations(layer, true)) layer.ownCss.add(numberOf(cssKey(a).target) + cssKey(a).key);
      layer.cssDirty = true;
    }
    host.style.display = "none";
  }

  /**
   * Force layout and re-query `getAnimations()` only when the layer's CSS animation set may have changed.
   * @param {Layer} layer @param {boolean} [force]
   */
  function cssAnimations(layer, force = false) {
    if (force || layer.cssDirty) {
      void layer.host.offsetHeight; // getAnimations() misses the animations of a layer that was only just displayed
      for (const a of layer.root.getAnimations()) {
        if (!(a instanceof CSSAnimation) || layer.css.has(a)) continue;
        if (!layer.conditionalCss && a.effect instanceof KeyframeEffect) {
          layer.conditionalCss = a.effect.getKeyframes().some((frame) => "display" in frame || "contentVisibility" in frame);
        }
        layer.css.add(a);
      }
      // It also leaves out finished ones, which a seek backwards needs again. Idle ones lost their element or class.
      for (const a of layer.css) if (a.playState === "idle") layer.css.delete(a);
      layer.cssDirty = false;
    }
    return layer.css;
  }

  /**
   * One that exists because of an `on` class starts when that class arrived, all others with the layer.
   * @param {Layer} layer @param {number} ms @param {number} [depth]
   * @returns {{ changed: boolean, next: number }}
   */
  function seekCss(layer, ms, depth = 0) {
    let changed = layer.cssDirty;
    let next = Infinity;
    for (const a of cssAnimations(layer)) {
      if (a.playState === "idle") continue;
      const { target, key } = cssKey(a);
      const by = layer.ownCss.has(numberOf(target) + key) ? null : /** @type {HTMLElement | null} */ (target.closest(".on[data-on]"));
      const onOffset = Number(by?.dataset.on ?? 0);
      const timing = a.effect?.getComputedTiming();
      const delay = Number(timing?.delay ?? 0);
      const end = Number(timing?.endTime);
      const local = Math.round((ms - onOffset) * 1e3) / 1e3;
      const time = local < delay && delay > 0 ? 0 : Math.min(local, end);
      if (a.playState !== "paused") { a.pause(); changed = true; }
      if (a.currentTime !== time) { a.currentTime = time; changed = true; }
      if (local < delay) next = Math.min(next, onOffset + delay);
      else if (!(local >= end)) next = Math.min(next, ms);
    }
    if (changed && layer.conditionalCss) {
      // A CSS keyframe can resize a container or reveal a subtree. Seek newly created
      // animations before taking this picture, bounding the work even for a cyclic style.
      const previous = new Set(layer.css);
      const active = cssAnimations(layer, true);
      if ([...active].some((a) => !previous.has(a))) {
        next = depth < 8 ? seekCss(layer, ms, depth + 1).next : ms;
      }
    }
    return { changed, next };
  }

  let dirty = true;

  /** @param {number} seconds */
  function seekAt(seconds) {
    const time = Math.round(seconds * 1e6) / 1e3; // hides floating point noise such as 0.30000000000000004
    let changed = false;
    let next = Infinity;
    /** @type {Set<HTMLElement> | null} */
    let reset = null;
    /** @type {Layer[] | null} */
    let activeCss = null;

    for (const layer of layers) {
      const active = time >= layer.start && time < layer.end;
      const display = active ? "flex" : "none";
      if (layer.host.style.display !== display) {
        layer.host.style.display = display;
        changed = true;
        if (layer.hasCss) layer.cssDirty = true;
      }
      if (!active) {
        if (layer.start > time) next = Math.min(next, layer.start);
        continue;
      }
      next = Math.min(next, layer.end);
      const ms = Math.round((time - layer.start) * 1e3) / 1e3;
      for (const tick of layer.ticks) {
        const res = tick(ms);
        if (res.changed) {
          changed = true;
          // Even a width tween can switch a descendant's animation through a container query.
          if (layer.hasCss) layer.cssDirty = true;
        }
        if (res.next < Infinity) next = Math.min(next, layer.start + res.next);
      }
      for (const motion of layer.motions) {
        // Without effect it is cancelled, not parked before or after: Chrome snaps an element with a parked animation to
        // other pixels, but only if it was active before, and then a frame would depend on the ones drawn earlier.
        const activeNow = ms >= motion.from && ms < motion.to;
        const now = !activeNow ? null : motion.constant || ms < motion.delay ? motion.from : Math.min(ms, motion.end);
        if (now !== motion.now) {
          changed = true;
          if (now === null) {
            motion.animation.cancel();
            // When a non-constant animation ends on an element that keeps painting, Blink can retain its prior
            // raster/subpixel state; detaching just that element resets it without clearing the whole page every frame.
            if (!motion.constant && motion.now !== null) {
              const target = /** @type {KeyframeEffect | null} */ (motion.animation.effect)?.target;
              const resetTarget = target instanceof HTMLElement ? target : layer.host;
              (reset ??= new Set()).add(resetTarget);
              if (layer.hasCss) layer.cssDirty = true;
            }
          } else {
            motion.animation.currentTime = now;
          }
          motion.now = now;
        }
        if (ms < motion.from) next = Math.min(next, layer.start + motion.from);
        else if (activeNow) {
          if (motion.constant) next = Math.min(next, layer.start + motion.to);
          else if (ms < motion.delay) next = Math.min(next, layer.start + motion.delay);
          else if (ms < motion.end) next = Math.min(next, time);
          else if (motion.to < Infinity) next = Math.min(next, layer.start + motion.to);
        }
      }
      if (layer.hasCss) (activeCss ??= []).push(layer);
    }

    if (reset) {
      for (const el of reset) el.style.contentVisibility = "hidden";
      void document.body.offsetHeight;
      for (const el of reset) el.style.contentVisibility = "";
    }

    if (activeCss) {
      for (const layer of activeCss) {
        const res = seekCss(layer, Math.round((time - layer.start) * 1e3) / 1e3);
        if (res.changed) changed = true;
        if (res.next < Infinity) next = Math.min(next, layer.start + res.next);
      }
    }

    if (footage.length) {
      seekFootage(seconds);
      changed = true;
      next = time;
    }
    if (changed) dirty = true;
    return { changed, next: Number.isFinite(next) ? Math.round(next * 1e3) / 1e3 : Infinity };
  }

  /** @param {number} seconds */
  function seek(seconds) {
    seekAt(seconds);
  }

  /**
   * Like seek(), for capture: reports whether anything visible changed since the last step and the earliest
   * timestamp (in ms) when the page can next change.
   * @param {number} seconds
   * @returns {[number, number]}
   */
  function step(seconds) {
    const { next } = seekAt(seconds);
    const wasDirty = dirty;
    dirty = false;
    return [wasDirty ? 1 : 0, Number.isFinite(next) ? next : 1e15];
  }

  // ───────────────────────────── Footage (previews only) ─────────────────────────────

  const footage = [...document.querySelectorAll(".footage")].map((node) => {
    const el = /** @type {HTMLElement} */ (node);
    return { el, media: /** @type {HTMLElement} */ (el.firstElementChild), shot: JSON.parse(el.dataset.shot ?? "{}") };
  });

  /** @param {number} seconds */
  function seekFootage(seconds) {
    for (const { el, media, shot } of footage) {
      const active = seconds >= shot.start && seconds < shot.end;
      el.style.display = active ? "block" : "none";
      if (!active) continue;
      const video = media instanceof HTMLVideoElement ? media : undefined;
      const now = shot.from + (seconds - shot.start) * shot.speed;
      if (video && Math.abs(video.currentTime - now) > 0.001) video.currentTime = now; // setting it again would start the search over
      const image = /** @type {HTMLImageElement} */ (media);
      const w = video ? video.videoWidth : image.naturalWidth;
      const h = video ? video.videoHeight : image.naturalHeight;
      if (!w || !h) continue;
      const { x, y, zoom } = focusAt(shot.focus, seconds, shot.steady);
      const scale = Math[shot.contain ? "min" : "max"](el.clientWidth / w, el.clientHeight / h) * zoom;
      const place = (/** @type {number} */ size, /** @type {number} */ room, /** @type {number} */ centre) =>
        size <= room ? (room - size) / 2 : Math.min(0, Math.max(room - size, room / 2 - centre * size));
      Object.assign(media.style, {
        width: `${w * scale}px`,
        height: `${h * scale}px`,
        left: `${place(w * scale, el.clientWidth, x)}px`,
        top: `${place(h * scale, el.clientHeight, y)}px`,
      });
    }
  }

  /** @typedef {{ t: number, x: number, y: number, zoom?: number, ease?: string }} FocusKey */

  /**
   * The same curve as focusAt in src/layout/crop.ts, so that the preview pans like the render.
   * @param {FocusKey[]} keys @param {number} seconds @param {boolean} steady  at an even speed, as B-roll zooms
   */
  function focusAt(keys, seconds, steady) {
    const i = keys.findLastIndex((k) => k.t <= seconds);
    const a = keys[Math.max(0, i)] ?? { t: 0, x: 0.5, y: 0.5 };
    const b = keys[i + 1];
    if (i < 0 || !b || b.ease === "cut") return { x: a.x, y: a.y, zoom: a.zoom ?? 1 };
    const length = b.t - a.t, u = (seconds - a.t) / length;
    const at = (/** @type {(k: FocusKey) => number} */ value) => {
      const [from, rise] = [value(a), value(b) - value(a)];
      if (steady) return from + rise * u;
      const [m0, m1] = [slope(keys, i, value) * length, slope(keys, i + 1, value) * length];
      return from + u * (m0 + u * (3 * rise - 2 * m0 - m1 + u * (m0 + m1 - 2 * rise)));
    };
    return { x: at((k) => k.x), y: at((k) => k.y), zoom: at((k) => k.zoom ?? 1) };
  }

  /** @param {FocusKey[]} keys @param {number} i @param {(k: FocusKey) => number} value */
  function slope(keys, i, value) {
    const [a, b, c] = [keys[i - 1], keys[i], keys[i + 1]];
    if (!a || !b || !c || b.ease === "cut" || c.ease === "cut") return 0;
    const [h0, h1] = [b.t - a.t, c.t - b.t];
    const [d0, d1] = [(value(b) - value(a)) / h0, (value(c) - value(b)) / h1];
    if (!(h0 > 0 && h1 > 0 && d0 * d1 > 0)) return 0;
    const [w0, w1] = [2 * h1 + h0, h1 + 2 * h0];
    return (w0 + w1) / (w0 / d0 + w1 / d1);
  }

  // ───────────────────────────── Checks ─────────────────────────────

  /** @param {Layer} layer @param {string} code @param {"error" | "warning"} severity @param {string} message @param {string} fix @returns {RuntimeProblem} */
  const problem = (layer, code, severity, message, fix) => ({ code, severity, layer: layer.id, message, fix });

  /** @param {Element} el */
  const quote = (el) => {
    const text = (el.textContent ?? "").replace(/\s+/g, " ").trim();
    return `"${text.length > 40 ? text.slice(0, 39) + "…" : text}"`;
  };

  /** Walks up through shadow roots. @param {Element} el @returns {Element | null} */
  const parentOf = (el) => el.parentElement ?? (/** @type {ShadowRoot} */ (el.getRootNode()).host ?? null);

  /** @typedef {{ left: number, top: number, right: number, bottom: number }} Edges */
  /** @param {Edges | undefined} a @param {Edges} b @returns {Edges} */
  const union = (a, b) => (a ? { left: Math.min(a.left, b.left), top: Math.min(a.top, b.top), right: Math.max(a.right, b.right), bottom: Math.max(a.bottom, b.bottom) } : b);
  /** How far `inner` sticks out of `outer`. @param {Edges} inner @param {Edges} outer */
  const beyond = (inner, outer) => Math.max(outer.left - inner.left, outer.top - inner.top, inner.right - outer.right, inner.bottom - outer.bottom);

  const pen = document.createElement("canvas").getContext("2d");

  /**
   * Where the letters really are. Line boxes are far taller than the letters in them, so comparing those would report
   * every tightly set headline.
   * @param {Text} node @param {CSSStyleDeclaration} style
   */
  function inkBoxes(node, style) {
    const range = document.createRange();
    range.selectNodeContents(node);
    const rects = [...range.getClientRects()].filter((r) => r.width > 0);
    if (!pen) return rects;
    pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const ink = pen.measureText(style.textTransform === "uppercase" ? node.data.toUpperCase() : node.data);
    return rects.map((r) => {
      const scale = r.height / (ink.fontBoundingBoxAscent + ink.fontBoundingBoxDescent);
      const baseline = r.top + ink.fontBoundingBoxAscent * scale;
      return { left: r.left, right: r.right, top: baseline - ink.actualBoundingBoxAscent * scale, bottom: baseline + ink.actualBoundingBoxDescent * scale };
    });
  }

  /** @typedef {{ layer: Layer, el: Element, ink: Edges[], all: Edges, size: number, allowed: boolean }} TextBlock */

  /** Elements that an `on` class has just set in motion. @param {Layer} layer */
  const switchedOn = (layer) => [...cssAnimations(layer)].flatMap((a) => {
    const { target, key } = cssKey(a), end = Number(a.effect?.getComputedTiming().endTime);
    return !layer.ownCss.has(numberOf(target) + key) && Number.isFinite(end) && Number(a.currentTime) < end ? [target] : [];
  });

  /** The pieces of text a viewer sees as one: a sentence with a colored word in it is one block. @param {Layer} layer @param {number} ms */
  function visibleText(layer, ms) {
    /** @type {Map<Element, TextBlock>} */
    const blocks = new Map();
    const switching = layer.hasCss ? switchedOn(layer) : [];
    for (const node of textNodes(layer.root)) {
      const parent = /** @type {Element} */ (node.parentElement);
      if (!parent || parent.closest("style") || !isSeen(parent)) continue;
      let el = parent;
      while (el.parentElement && getComputedStyle(el).display.startsWith("inline")) el = el.parentElement;
      if (layer.moving.some((m) => ms >= m.from && ms < m.to && m.el.contains(parent))) continue;
      if (switching.some((target) => target.contains(parent))) continue;
      const style = getComputedStyle(parent);
      const ink = inkBoxes(node, style);
      if (!ink.length) continue;
      const matrix = parent instanceof SVGGraphicsElement ? parent.getScreenCTM() : null;
      const size = parseFloat(style.fontSize) * (matrix ? Math.hypot(matrix.a, matrix.b) : 1);
      const block = blocks.get(el);
      const all = /** @type {Edges} */ (ink.reduce(union, block?.all));
      if (block) Object.assign(block, { ink: [...block.ink, ...ink], all, size: Math.min(size, block.size) });
      else blocks.set(el, { layer, el, ink, all, size, allowed: !!el.closest('[data-allow~="overlap"]') });
    }
    return [...blocks.values()];
  }

  /** @param {Element} el */
  function isSeen(el) {
    if (!el.checkVisibility({ visibilityProperty: true })) return false;
    let opacity = 1;
    for (let e = /** @type {Element | null} */ (el); e; e = parentOf(e)) opacity *= Number(getComputedStyle(e).opacity);
    return opacity > 0.3;
  }

  /** The nearest box that clips this element, if any. @param {Element} el */
  function clipOf(el) {
    for (let e = el; e; e = /** @type {Element} */ (e.parentElement)) if (getComputedStyle(e).overflowX !== "visible") return e.getBoundingClientRect();
    return undefined;
  }

  /** Share of the smaller text that lies on the other one. @param {TextBlock} a @param {TextBlock} b */
  function overlap(a, b) {
    const area = (/** @type {Edges} */ e) => Math.max(0, e.right - e.left) * Math.max(0, e.bottom - e.top);
    let shared = 0;
    for (const p of a.ink)
      for (const q of b.ink)
        if (p.left < q.right && q.left < p.right)
          shared += area({ left: Math.max(p.left, q.left), top: Math.max(p.top, q.top), right: Math.min(p.right, q.right), bottom: Math.min(p.bottom, q.bottom) });
    const sum = (/** @type {Edges[]} */ list) => list.reduce((total, e) => total + area(e), 0);
    return shared / Math.max(1, Math.min(sum(a.ink), sum(b.ink)));
  }

  /** @param {number} seconds @returns {RuntimeProblem[]} */
  function inspect(seconds) {
    seek(seconds);
    const frame = { left: 0, top: 0, right: document.body.clientWidth, bottom: document.body.clientHeight };
    /** @type {RuntimeProblem[]} */
    const problems = [];
    /** @type {TextBlock[]} */
    const seen = [];
    for (const layer of layers) {
      if (layer.host.style.display === "none") continue;
      problems.push(...layer.problems);
      const box = layer.host.getBoundingClientRect();
      for (const block of visibleText(layer, seconds * 1000 - layer.start)) {
        const clip = clipOf(block.el);
        if (beyond(block.all, frame) > 4) problems.push(problem(layer, "text-cut-off", "error", `${quote(block.el)} runs ${Math.round(beyond(block.all, frame))} px out of the frame.`, "Shorten the text, or add fit to its element."));
        else if (clip && beyond(block.all, clip) > 4) problems.push(problem(layer, "text-cut-off", "error", `${quote(block.el)} is cut off by the box it is in.`, "Shorten the text, make the box larger, or add fit to the text."));
        else if (beyond(block.all, box) > 12) problems.push(problem(layer, "text-outside-layer", "warning", `${quote(block.el)} runs ${Math.round(beyond(block.all, box))} px out of the scene's region.`, "Shorten the text, or use a larger region."));
        if (block.size < MIN_FONT - 0.5) problems.push(problem(layer, "tiny-text", "warning", `${quote(block.el)} is ${Math.round(block.size)} px and can't be read on a phone.`, `Use fewer words or a larger region, or set a font-size of at least ${MIN_FONT}px in the template.`));
        for (const other of seen) {
          const share = block.allowed || other.allowed ? 0 : overlap(block, other);
          if (share > 0.08) problems.push(problem(layer, "text-overlap", share > 0.3 ? "error" : "warning", `${quote(block.el)} covers ${quote(other.el)}${other.layer === layer ? "" : ` of "${other.layer.id}"`}.`, 'Move one of them, show them one after the other, or add data-allow="overlap" if it is meant to look like this.'));
        }
        seen.push(block);
      }
    }
    return problems;
  }

  // ───────────────────────────── Start ─────────────────────────────

  /** @type {Promise<{ problems: RuntimeProblem[] }> | undefined} */
  let started;

  async function start() {
    /** @type {RuntimeProblem[]} */
    const problems = [];
    await Promise.all([...document.fonts].map((font) => font.load().catch(() => {
      problems.push({ code: "font-missing", severity: "error", layer: "", message: `The font ${font.family} did not load.`, fix: "Serve the files listed in the document's assets, fonts included." });
    })));
    await Promise.all(layers.flatMap((layer) => [...layer.root.querySelectorAll("img")].map((img) => {
      img.decoding = "sync";
      return img.decode().catch(() => {
        layer.problems.push(problem(layer, "image-missing", "error", `The picture ${img.alt ? `"${img.alt}" ` : ""}did not load.`, "Check that the file exists and is a PNG, JPEG, WebP or GIF picture."));
      });
    })));
    for (const layer of layers) prepare(layer);
    seek(0);
    return { problems: [...problems, ...layers.flatMap((layer) => layer.problems)] };
  }

  /** @type {any} */ (globalThis).__fleece = { ready: () => (started ??= start()), seek, step, inspect };
})
