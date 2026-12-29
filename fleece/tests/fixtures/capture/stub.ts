import type { Film } from "../../../src/capture/overlay.ts";
import type { PageSource } from "../../../src/capture/page.ts";

/**
 * A small page with its own runtime, so that capture is tested without templates. Its content is the kind that
 * goes wrong: scaled entrances and exits (Chrome keeps the resolution of moving layers), blur, a number that is
 * animated on the main thread, an endless spin on a tilted plane, a stroke that draws itself, and emoji.
 */
export const film: Film = {
  width: 540, height: 960, scale: 0.5, fps: 30, frames: 150,
  layers: [
    { id: "price", kind: "scene", start: 0.5, end: 2.5 },
    { id: "spin", kind: "scene", start: 1.2, end: 2.2 },
    { id: "words", kind: "caption", start: 3.5, end: 4.5 },
  ],
};

const layers = [
  `<style>.b{font:900 200px/1.2 sans-serif;color:#ffe600;-webkit-text-stroke:14px #000;paint-order:stroke;text-shadow:0 10px 20px #0008}
     .p{display:inline-block;background:#fff;color:#111;border-radius:40px;padding:20px 50px;font:60px sans-serif}</style>
   <div class="b" data-a="slam" data-at="200">$1,250</div><div class="p" data-a="rise" data-at="600">for one night</div>`,
  `<style>@keyframes turn{to{rotate:360deg}} .s{animation:turn 3s linear infinite;width:200px;height:200px;margin:auto;background:conic-gradient(red,blue,red);border-radius:50%;will-change:transform} .tilt{transform:perspective(500px) rotateY(50deg)}
     .bar{height:60px;width:calc(var(--p)*900px);background:linear-gradient(90deg,red,blue);border-radius:30px} .p{font:60px sans-serif;color:#fff}</style>
   <div class="tilt"><div class="s"></div></div><div class="bar" data-a="grow" data-at="100"></div><div class="p" data-a="blur" data-at="300">soft \u{1F600}</div>
   <svg width="300" height="200"><path d="M10 100C50 10 250 10 290 150" stroke="lime" stroke-width="12" fill="none" pathLength="1" stroke-dasharray="1" data-a="draw" data-at="100"/></svg>`,
  `<style>.c{font:900 120px/1.2 sans-serif;color:#fff;-webkit-text-stroke:12px #000;paint-order:stroke}</style><div class="c" data-a="slam" data-at="0">stays still</div>`,
];

const html = `<!doctype html><meta charset="utf-8"><style>@property --p{syntax:"<number>";inherits:true;initial-value:0}body{margin:0;background:transparent}
.l{position:absolute;left:0;width:1080px;text-align:center;display:none}</style>
${film.layers.map(({ id, start, end }, i) => `<div class="l" data-id="${id}" data-start="${start * 1000}" data-end="${end * 1000}" style="top:${[200, 700, 1500][i]}px"><template shadowrootmode="open">${layers[i]}</template></div>`).join("\n")}`;

const runtime = String.raw`(() => {
  const KEYS = {
    slam: [{ scale: 2.4, opacity: 0 }, { scale: 0.94, opacity: 1, offset: 0.75 }, { scale: 1, opacity: 1 }],
    rise: [{ translate: "0 70px", opacity: 0 }, { translate: "0 0", opacity: 1 }],
    blur: [{ scale: 0, filter: "blur(30px)" }, { scale: 1, filter: "blur(0px)" }],
    grow: [{ "--p": 0 }, { "--p": 1 }],
    draw: [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
  };
  const layers = [...document.querySelectorAll(".l")].map((box) => ({ box, start: +box.dataset.start, end: +box.dataset.end, animations: [] }));
  const show = (layer, on) => { layer.box.style.display = on ? "block" : "none"; };
  globalThis.__fleece = {
    async ready() {
      for (const layer of layers) {
        show(layer, true);
        const root = layer.box.shadowRoot, length = layer.end - layer.start;
        layer.animations = [...root.querySelectorAll("[data-a]")].map((e) => e.animate(KEYS[e.dataset.a], { duration: 400, delay: +e.dataset.at, fill: "both", easing: "ease-out" }));
        layer.animations.push(layer.box.animate([{ opacity: 1, scale: 1 }, { opacity: 0, scale: 0.7 }], { duration: 160, delay: length - 160, fill: "both" }));
        for (const a of layer.animations) a.pause();
      }
      await Promise.all([...document.fonts].map((font) => font.load().catch(() => {})));
      this.seek(-1);
      return { problems: [] };
    },
    seek(seconds) {
      const now = seconds * 1000;
      for (const layer of layers) {
        const on = now >= layer.start && now < layer.end;
        show(layer, on);
        if (!on) continue;
        void layer.box.offsetHeight;
        // CSS animations start anew whenever their layer is displayed again.
        const css = layer.box.shadowRoot.getAnimations().filter((a) => a instanceof CSSAnimation);
        for (const a of [...layer.animations, ...css]) { if (a.playState !== "paused") a.pause(); a.currentTime = now - layer.start; }
      }
    },
    step(seconds) {
      this.seek(seconds);
      return [1, Math.round(seconds * 1e6) / 1e3];
    },
    inspect(seconds) {
      return [{ code: "seen", severity: "warning", layer: layers.find((l) => seconds * 1000 >= l.start && seconds * 1000 < l.end)?.box.dataset.id ?? "", message: "at " + seconds, fix: "none" }];
    },
  };
})()`;

export const source: PageSource = { html, assets: {}, runtime };
/** The same runtime with other content in the page. */
export const pageWith = (content: string, assets: Record<string, string> = {}): PageSource => ({ html: html + content, assets, runtime });
