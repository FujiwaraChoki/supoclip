import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { parse as parse5Parse, parseFragment, serialize } from "parse5";
import { parseTemplate } from "../../../src/template/index.ts";
import { expand, problemsOf, source, template } from "./helpers.ts";

/** Each of these must be refused with an error, whatever its code. */
const HOSTILE_SCENES = [
  "<script>alert(1)</script>",
  "<SCRIPT>alert(1)</SCRIPT>",
  "<div onclick='x()'>a</div>",
  "<div ONMOUSEOVER=x()>a</div>",
  "<div on='@start' onload=x>a</div>",
  "<iframe src='x'></iframe>",
  "<object data='x'></object>",
  "<embed src='x'>",
  "<link rel='stylesheet' href='https://example.com/a.css'>",
  "<meta http-equiv='refresh' content='0;url=https://example.com'>",
  "<base href='https://example.com/'>",
  "<form action='x'></form>",
  "<input value='x'>",
  "<video src='x'></video>",
  "<audio src='x'></audio>",
  "<canvas></canvas>",
  "<template><script>x</script></template>",
  "<template shadowrootmode='open'><img src='https://example.com/x'></template>",
  "<slot></slot>",
  "<style>a{}</style>",
  "<title>x</title>",
  "<textarea></textarea>",
  "<noscript><img src=x></noscript>",
  "<xmp><b></xmp>",
  "<plaintext>",
  "<marquee>x</marquee>",
  "<x-widget></x-widget>",
  "<math><mtext><img src=x></mtext></math>",
  "<math><annotation-xml encoding='text/html'><b>x</b></annotation-xml></math>",
  "<a href='https://example.com'>x</a>",
  "<img src='https://example.com/a.png'>",
  "<img src='//example.com/a.png'>",
  "<img src='data:image/svg+xml,<svg onload=x>'>",
  "<img src='asset:abc'>",
  "<img src='/etc/passwd'>",
  "<img src='file:///etc/passwd'>",
  "<img srcset='https://example.com/a.png 1x'>",
  "<img src='&#104;ttps://example.com/a.png'>",
  "<image src='https://example.com/a.png'>",
  "<div background='https://example.com/a.png'>x</div>",
  "<svg><script>x</script></svg>",
  "<svg><foreignObject><div>x</div></foreignObject></svg>",
  "<svg><animate attributeName='href' to='javascript:x'/></svg>",
  "<svg><set attributeName='href' to='https://example.com'/></svg>",
  "<svg><animateTransform attributeName='transform'/></svg>",
  "<svg><animateMotion path='M0'/></svg>",
  "<svg><a href='#x'><path d='M0'/></a></svg>",
  "<svg><a xlink:href='javascript:x'><path d='M0'/></a></svg>",
  "<svg><use href='https://example.com/a.svg#x'/></svg>",
  "<svg><use xlink:href='#x'/></svg>",
  "<svg><use href='data:image/svg+xml,x#a'/></svg>",
  "<svg><use href='#'/></svg>",
  "<svg><image href='https://example.com/a.png'/></svg>",
  "<svg><filter id='f'><feImage href='https://example.com/a.png'/></filter></svg>",
  "<svg><style>@import 'x';</style></svg>",
  "<svg><title><img src=x></title></svg>",
  "<svg><desc><b>x</b></desc></svg>",
  "<svg><path fill='url(https://example.com/a.svg#p)' d='M0'/></svg>",
  "<svg><path fill='u\\72l(https://example.com/a)' d='M0'/></svg>",
  "<svg><path style='fill:url(//example.com/a)' d='M0'/></svg>",
  "<svg><path mask='image-set(\"https://example.com/a\" 1x)' d='M0'/></svg>",
  "<svg><g id='a'><use href='#b'/><use href='#b'/></g></svg>",
  "<svg><use id='a' href='#a'/></svg>",
  "<div style='background:url(https://example.com/a)'>x</div>",
  "<div style='background:url(&quot;https://example.com/a&quot;)'>x</div>",
  "<div style='position:fixed'>x</div>",
  "<div style='} .b{color:red'>x</div>",
  "<div style='color:red;}'>x</div>",
  "<div data-in='pop'>x</div>",
  "<div data-at='5'>x</div>",
  "<div data-allow='everything'>x</div>",
  "<div contenteditable>x</div>",
  "<div is='x-y'>x</div>",
  "<div part='x'>x</div>",
  "<div tabindex=0 autofocus>x</div>",
  "<{{x}}>",
  "<div {{x}}='1'>x</div>",
  "<div style='mix-blend-mode:screen'>x</div>",
];

const HOSTILE_CSS = [
  "@import 'https://example.com/a.css';",
  "@import url(https://example.com/a.css);",
  "@IMPORT url(//example.com);",
  "@\\69mport 'x';",
  "@i\\mport 'x';",
  "@/**/import 'x';",
  "@font-face { font-family: x; src: url(https://example.com/a.woff) }",
  "@font-face { font-family: x; src: local(Arial) }",
  "@charset 'x';",
  "@namespace svg url(http://example.com);",
  "@property --x { syntax: '<url>'; inherits: false; initial-value: url(x) }",
  "@media print { .a { color: red } }",
  "@layer a { .a { color: red } }",
  "@page { margin: 0 }",
  "@supports (background: url(https://example.com/a)) { .a { color: red } }",
  "@container style(--x: url(https://example.com/a)) { .a { color: red } }",
  ".a { background: url(https://example.com/a) }",
  ".a { background: URL( 'https://example.com/a' ) }",
  ".a { background: u\\72l(https://example.com/a) }",
  ".a { background: \\75 rl(https://example.com/a) }",
  ".a { background: url(ht\\tps://example.com) }",
  ".a { background: url(data:image/png;base64,AAAA) }",
  ".a { background: url('//example.com/a') }",
  ".a { background: url(asset:abc) }",
  ".a { background: url(#a, 'https://example.com') }",
  ".a { background: url() }",
  ".a { background: url(https://example.com/a",
  ".a { background: image-set('https://example.com/a' 1x) }",
  ".a { background: -webkit-image-set(url(https://example.com/a) 1x) }",
  ".a { background: image('https://example.com/a') }",
  ".a { background: src('https://example.com/a') }",
  ".a { background: -webkit-cross-fade(url(a), url(b), 50%) }",
  ".a { background: cross-fade(red, blue) }",
  ".a { background: element(#a) }",
  ".a { background: paint(worklet) }",
  ".a { content: attr(title) }",
  ".a { width: attr(data-x type(<length>)) }",
  ".a { width: env(safe-area-inset-top) }",
  ".a { width: expression(alert(1)) }",
  ".a { width: random(1px, 2px) }",
  ".a { --x: url(https://example.com/a); background: var(--x) }",
  ".a { background: var(--x, url(https://example.com/a)) }",
  ".a { --x: { background: url(https://example.com/a) } }",
  ".a { behavior: url(a.htc) }",
  ".a { -moz-binding: url(a.xml#b) }",
  ".a { filter: progid:DXImageTransform.Microsoft.AlphaImageLoader(src='x') }",
  ".a { filter: url(https://example.com/f.svg#a) }",
  ".a { cursor: url(https://example.com/a), auto }",
  ".a { list-style: url(https://example.com/a) }",
  ".a { border-image: url(https://example.com/a) 1 }",
  ".a { -webkit-mask-image: url(https://example.com/a) }",
  ".a { offset-path: url(https://example.com/a) }",
  ".a { transition: all 1s }",
  ".a { TRANSITION: all 1s }",
  ".a { -webkit-transition: all 1s }",
  ".a { transition-duration: 1s }",
  ".a { t\\72ansition: all 1s }",
  ".a { position: fixed }",
  ".a { position: FIXED }",
  ".a { position: f\\69xed }",
  ".a { --p: fixed; position: var(--p) }",
  ".a { position: sticky }",
  ".a { backdrop-filter: blur(4px) }",
  ".a { -webkit-backdrop-filter: blur(4px) }",
  ".a { animation-timeline: scroll() }",
  ".a { animation-timeline: --t }",
  ".a { opacity: 1 !important }",
  ".a { color: red } } .b { color: red }",
  ".a { color: red",
  ".a { color: red; nonsense }",
  "<!-- .a { color: red } -->",
  ":host { position: absolute }",
  ":host { display: block }",
  ":host { & { width: 5000px } }",
  ":host(.a) { color: red }",
  ":host-context(body) { color: red }",
  ".a:is(:host, .b) { color: red }",
  ".a:hover { color: red }",
  "::slotted(b) { color: red }",
  "::part(x) { color: red }",
  "@keyframes 'x' { from { top: 0 } }",
  "@keyframes pop { from { top: 0 } }",
  `.a { width: calc(${"(".repeat(20_000)}1px${")".repeat(20_000)}) }`,
];

describe("hostile templates", () => {
  for (const scene of HOSTILE_SCENES) {
    it(`refuses ${scene.slice(0, 70)}`, () => {
      const { template: t, problems } = parseTemplate(source({ scene }), "t.html");
      assert.equal(t, undefined);
      assert.ok(problems.some((p) => p.severity === "error"), JSON.stringify(problems));
      for (const p of problems) assert.ok(p.fix && p.message && /^t\.html(:\d+| example)$/.test(p.where), JSON.stringify(p));
    });
  }

  for (const style of HOSTILE_CSS) {
    it(`refuses ${style.slice(0, 70)}`, () => {
      const { template: t, problems } = parseTemplate(source({ style }), "t.html");
      assert.equal(t, undefined);
      assert.ok(problems.some((p) => p.severity === "error"), JSON.stringify(problems));
    });
  }

  it("cannot leave the style element", () => {
    assert.equal(parseTemplate(source({ style: ".a{}</style><script>x</script><style>" })).template, undefined);
    const t = template({ style: `.a::after { content: "\\3c/style><script>x</script>" }` });
    assert.ok(!/<\/style/i.test(t.css), t.css);
    const page = parse5Parse(`<style>${t.css}</style>`);
    assert.ok(!serialize(page).includes("<script>x</script></head>"));
    assert.equal((serialize(page).match(/<\/style>/g) ?? []).length, 1);
  });

  it("refuses files that are too big, too deep or have too many elements", () => {
    assert.equal(problemsOf({ scene: "x".repeat(70_000) })[0]?.code, "template-too-big");
    for (const scene of ["<b>".repeat(20_000), "<div>".repeat(41) + "</div>".repeat(41), "<b></b>".repeat(401)]) {
      const started = performance.now();
      assert.ok(problemsOf({ scene }).some((p) => p.code === "template-too-big" || p.code === "unclosed-tag"));
      assert.ok(performance.now() - started < 1000);
    }
    assert.ok(problemsOf({ scene: "\u0000" }).some((p) => p.code === "bad-character"));
  });

  it("never returns more than a readable number of problems", () => {
    assert.ok(problemsOf({ scene: "<div x>a</div>".repeat(300) }).length <= 51);
    assert.ok(problemsOf({ style: ".a{colr:red}".repeat(1000) }).length <= 51);
  });

  it("does not let nested lists explode", () => {
    const props = '<prop name="items" type="list" max="40">x<prop name="label">y</prop></prop>';
    const nested = (depth: number): string => (depth ? `<div each="items">${nested(depth - 1)}</div>` : "x");
    const t = template({ props, scene: nested(20) });
    const items = Array.from({ length: 40 }, () => ({ label: "x" }));
    const started = performance.now();
    assert.throws(() => expand(t, { items }), /scene-too-big/);
    assert.ok(performance.now() - started < 1000);
    const wide = template({ props, scene: `<div each="items">${'<b each="items">{{item.label}}</b>'.repeat(1)}</div>` });
    assert.throws(() => expand(wide, { items: items.map(() => ({ label: "y".repeat(200) })) }), /scene-too-big/);
  });
});

describe("hostile props", () => {
  const NASTY = [
    "<script>alert(1)</script>", "</div><img src=x onerror=y>", '" onload="x', "' onload='x", "{{secret}}", "{{label}}", "$&$1$`",
    "</style><b>", "&lt;b&gt;", "&#60;b&#62;", "</template>", "<!--", "-->", "]]>", "javascript:x", "\u202Eabc", "\u0000\u0007x",
    "\uD83D", "asset:0123",
  ];

  it("shows them as text, in text and in attributes", () => {
    const props = '<prop name="label" max="60">x</prop><prop name="photo" type="image">x</prop>';
    const t = template({ props, scene: '<div>{{label}}</div><img src="{{photo}}" alt="{{label}}" if="photo">' });
    for (const label of NASTY) {
      const { html } = expand(t, { label, photo: "/a.png" });
      const tree = parseFragment(html);
      const elements = tree.childNodes.filter((n) => "tagName" in n);
      assert.deepEqual(elements.map((e) => e.tagName), ["div", "img"], html);
      const [div, img] = elements as [(typeof elements)[0], (typeof elements)[0]];
      const expected = label.toWellFormed().replace(/[\u0000-\u001F]/g, "");
      assert.equal((div.childNodes[0] as { value: string }).value, expected);
      assert.deepEqual(img.attrs.map((a) => a.name), ["src", "alt"]);
      assert.equal(img.attrs[1]?.value, expected);
      assert.equal(serialize(tree), html, "reading the HTML again must give the same tree");
    }
  });

  it("keeps free text out of style, class, id and paint attributes", () => {
    const props = '<prop name="label" required>x</prop>';
    for (const attribute of ["style", "class", "id", "dir", "lang", "tween", "at", "dur", "count-from", "in"]) {
      const found = problemsOf({ props, example: '{"label":"a"}', scene: `<div ${attribute}="{{label}}">x</div>` });
      assert.ok(found.some((p) => p.code === "placeholder-type"), attribute);
    }
    assert.ok(problemsOf({ props, example: '{"label":"a"}', scene: '<svg><path fill="{{label}}" d="{{label}}"/></svg>' }).length >= 2);
  });

  it("refuses colours that carry anything else", () => {
    const t = template({ props: '<prop name="tint" type="color">x</prop>', scene: '<div if="tint" style="color:{{tint}}">x</div>' });
    for (const tint of ["red;background:url(https://example.com)", "url(#a)", "var(--x)", "var(--font-body)", "var(--accent, url(x))", "rgb(1,2,3);", "red}", "expression(1)", "rgb(url(x))", "image(red)", "#12", "not-a-colour", "red/**/", "color-mix(in srgb, red, blue)"]) {
      assert.throws(() => expand(t, { tint }), /bad-color/, tint);
    }
    for (const tint of ["#fff", "#FF7A00", "#ff7a0080", "red", "rgb(1 2 3 / 50%)", "hsl(120deg, 50%, 50%)", "var(--accent)"]) {
      assert.ok(expand(t, { tint }).html.includes(`color:${tint}`), tint);
    }
  });

  it("refuses pictures that are not local files", () => {
    const t = template({ props: '<prop name="photo" type="image">x</prop>', scene: '<img if="photo" src="{{photo}}">' });
    for (const photo of ["https://example.com/a.png", "//example.com/a.png", "data:image/png;base64,AA", "file:///etc/passwd", " javascript:x", "\\\\host\\a.png", "a\0.png", 5]) {
      assert.throws(() => expand(t, { photo }), /bad-image/, String(photo));
    }
  });
});

describe("templates that would draw without end", () => {
  const code = (parts: Parameters<typeof problemsOf>[0]) => problemsOf(parts).map((p) => p.code);
  it("refuses masks, clip paths and filters inside something that can be referred to", () => {
    for (const name of ["mask", "clip-path", "filter"]) {
      assert.deepEqual(code({ scene: `<svg><mask id="a"><g ${name}="url(#b)"><path d="M0"/></g></mask></svg>` }), ["reference-in-id"], name);
      assert.deepEqual(code({ scene: `<svg><mask id="a"><path style="${name}: url(#b)" d="M0"/></mask></svg>` }), ["css-reference"], name);
      assert.deepEqual(code({ style: `.a { ${name}: url(#b) }`, scene: '<p class="a">x</p>' }), ["css-reference"], name);
    }
    assert.deepEqual(code({ style: ".a { --m: url(#b); clip-path: var(--m) }", scene: '<p class="a">x</p>' }), ["css-reference"]);
  });
  it("allows one that stands on its own, and gradients anywhere", () => {
    assert.deepEqual(code({ style: ".lit { fill: url(#ramp) }", scene: '<svg><defs><clipPath id="hole"><path class="lit" d="M0"/></clipPath><linearGradient id="ramp"><stop offset="0"/></linearGradient></defs><g clip-path="url(#hole)"><path fill="url(#ramp)" d="M0"/></g></svg>' }), []);
  });
});
