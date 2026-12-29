# How Fleece works

Fleece turns footage, a transcript and a short description of scenes into a finished vertical video. People and AI agents write plain HTML and name spoken words; the engine does the rest.

```
video.html or project.json
        │  parse                                    src/project
        ▼
Project ──► resolve ──► ResolvedVideo               src/project, src/layout, src/template
             (words → seconds, props → HTML, free regions, captions, sound cues, checks)
        ┌───────────────┴───────────────┐
        ▼                               ▼
 one transparent HTML document     footage filter graph + sound mix
 drawn frame by frame in Chrome    src/media, src/audio
 src/runtime, src/capture               │
        └──────────► FFmpeg ◄───────────┘
                       ▼
                    video.mp4
```

Rules that keep it fast, safe and repeatable:

- **Chrome only draws the overlay.** Footage never goes through the browser. Chrome captures a 1080-wide document with `HeadlessExperimental.beginFrame`. Fleece stores the PNGs in a MOV and FFmpeg composites them. When supported captions, hooks or credits fit in a shorter window, Chrome can capture just those rows at the same scale. Other scenes use the full window. The MOV has one track per window size and a note telling FFmpeg which track and rows to blend at each moment. Both tracks share a clock and point back to stored pictures during holds.
- **A frame depends only on its time.** Every animation is paused and seeked. Nothing may use the clock, random numbers, CSS transitions or page scripts. Rendering frames 0 to 900 in one process or in four gives the same pixels.
- **Templates are data.** Page JavaScript is off, there is no network, and every URL the page asks for is answered from a list Fleece built. This holds even if a check misses something.
- **All text is bound and escaped in Node.** The browser gets finished HTML with times in milliseconds. What needs measuring (`fit`) or drawing over time (`count`, `tween`, animations) is the runtime's job.
- **A bad scene never costs the video.** A scene is left out and reported when its props or times are wrong, when neither speech nor evidence backs its facts, or when Chrome finds its text cut off or covered. The rest is laid out and looked at again without it. One frame of every scene is really painted, because a template can pass every check and still take minutes to draw. Strict mode fails instead. Only problems with the clips, the sources or the file itself stop the video.
- **Frames are counted, not timed.** Every stream in the FFmpeg graph has a time base of one frame. In microseconds, two streams round differently and an overlay slips by a frame.
- **Pay only for what changes the picture.** Blending is done in RGB and costs as much as encoding, so only the stretches and rows that the overlay uses go through it. A moving camera is two crops and scalings with sizes chosen per frame (`chooseSteps` in `src/media/view.ts`), within about 0.05 pixels of where it should be; FFmpeg's `perspective` costs ten times as much. Clips that follow each other closely in a source share a decoder, because each one open on 4K holds about 100 MB.
- **The peak target is for the finished video.** The mixer measures loudness with `ebur128` and sets the limiter 0.4 dB below `truePeak`. AAC can raise short peaks by more than that margin. [Check the decoded export](deploy.md#measuring-the-workers-fleece-layer) when the ceiling matters.
- **Nothing grows without a limit.** A project may come from anybody and shares its process with other jobs, so everything it brings has a ceiling before anything is allocated for it: size of the files, number of entries (`src/project/validate.ts`), pixels of a picture, seconds of the finished video (`maxDuration`), elements of a template (`src/template/limits.ts`).
- **FFmpeg opens files, and nothing else.** Only the formats people have footage in, only the `file` protocol, and no `%d` patterns, so a file cannot name another one (`CONFINED` in `src/media/ffmpeg.ts`). Scenes get their pictures under `/assets/<hash>`, never by name.
- **Released templates do not change.** `templates.lock.json` pins each `name@version` to a hash. A new look is a new version.

## Coordinates and layers

The design space is always 1080 wide (1080 x 1920 for 9:16). Chrome's device scale factor turns it into output pixels, so templates use `px` and never care about 720p or 1080p.

Each scene or caption group is a **layer**: an absolutely positioned box with its own shadow root, so CSS from one template cannot reach another. The layer is a size container; `cqw` and `cqh` work. Its content is a column, centred, by default.

A scene takes one of three places, top, center or bottom, or a height between them (`scenePlaces` in `src/layout/safe-areas.ts`). `chooseRegion` weighs which one hides the fewest faces and subjects, and still leaves the captions somewhere to go: a scene slides a little when that lets them fit beside it. If a card with "auto" would lie on somebody's face wherever it goes, it is left out with the warning `scene-hides-face`; a region that is asked for is always used. The same goes for the picture's own words (`framing.writing`: code, a slide, a sign), with the warning `scene-hides-words`; the headline stays and takes the best place there is. Captions keep off those words too where they can.

Captions sit low in the picture, at 70% of its height, and stay there: people read them without looking for them. When a scene is there, or somebody's eyes or mouth, they take the nearest free height instead (`captionPlaces` in `src/layout/safe-areas.ts`). Moving has a high price, a lower one at a cut or when a scene leaves, so they stay where they are unless a face would be covered for seconds. Closer than 80 pixels to a scene, the two read like one text, so captions keep that distance where they can. A `position` in the video file is kept, whatever it covers, unless a scene is on it. When a small camera suddenly fills the frame (a zoom of 1.8 or more in one cut), captions leave the face at that cut and return at the next. Under a streamer's camera (a `panels` face across the top for most of the video) their home is the line where the camera meets the game.

A caption is gone when the shot changes, unless its words are still being said. Beside a scene from a `verbatim` template there are no captions with the same words.

The headline (`hook`) opens the video complete, on its first frame, and leaves with the shot it was set on once it can have been read. Captions run beside it from the first word, also when it says the same: many people watch without sound, and the first seconds decide. It takes the place that hides no face and leaves the captions theirs.

Captions with a field `part` are set like type: `setType` in `src/project/captions.ts` picks the word a group is about (a number, a marked word, else the longest that says something) and makes it large. Words such as "and" never are, and are never coloured by the planner.

### The camera

One angle is cut like three (`src/layout/rhythm.ts`). A clip with `framing` changes between a wide, a middle and a close size by hard cuts, on the first word of a thought, close on the words in `punches`, and on the frame where speech was cut out (`framing.jumps`), so that the jump looks like a cut. Each size is held for a few seconds (`framing.energy`: calm, bold, max) and creeps in by about 1% a second. Shots without a person keep their crop, and so do stretches of several pictures in one frame (`framing.panels`), except that a panel's `face` fills the screen for a moment when that person says something strong and is wholly in their picture. A panel marked `still` (a call, a lesson) is left alone. `framing.fitted` names the stretches in which the footage is a smaller picture over a blurred copy of itself: text goes beside that picture.

`grade: "auto"` gives each shot the range of light a phone needs, within narrow limits (`src/layout/grade.ts`), from the light measured with the faces. Shots that measure alike get the same correction. `framing` and `grade` can only be set in JSON projects.

Crops keep still as long as somebody stays in view, and are placed so that no face is cut by the edge. When people drift out of a still crop, it drifts along.

Faces do not tell what a moment is about: the largest one may belong to a bystander, and a flame or a screen has none. So a source can also hold `subjects`: at some moments, the box of what the picture has to show. `planVideo` fills them in from numbered pictures. Between two moments a face takes its box along, anything else glides, and where two boxes lie apart the subject jumps halfway (`src/layout/subject.ts`). A face partly in a box is taken whole, and a box the size of a head beside a face is moved onto it, because models point a little off. The crop then follows the subject instead of the faces, and cuts inside the shot where it jumps, which looks like a second camera. Scenes and captions keep clear of the subject too, but a face weighs more.

## Template file

One file per version, `templates/<name>/<version>.html`:

```html
<template-info name="price" version="1" kind="scene" min="1.2s" max="6s" regions="top center bottom"
  hold="0.6s" use="One number or amount is the point of the sentence."
  avoid="Two numbers are being compared: use versus."></template-info>

<prop name="value" type="text" max="12" required fact lands>The number exactly as spoken, like "$150,000".</prop>
<prop name="label" type="text" max="24" fact>What the number is.</prop>
<prop name="items" type="list" min="2" max="4" lands>Steps, in spoken order.
  <prop name="label" type="text" max="18" required>Up to three words.</prop>
</prop>

<example duration="3">{ "props": { "value": "$150,000", "label": "for one night" }, "at": { "value": 0.6 } }</example>

<style> .big { font-size: 230px } </style>

<scene>
  <div class="loud accent big" in="slam" at="@value" sfx="impact" count fit>{{value}}</div>
  <div class="pill" if="label" in="rise" at="@value +0.3s">{{label}}</div>
</scene>
```

`verbatim` marks a template that shows words as they are said, such as a quote. Captions leave out what such a scene already shows word for word, and a planned one ends as soon as it is read; the opening line stays for the 2.6 seconds that belong to the opening.

`hold` is how long the scene must stay after its last landing (default 0.6 s). A scene that is asked to end sooner stays that long when nothing is in the way, and so does one that a model planned.

A caption template needs a list prop `words` with a text `text` and a boolean `key`, and no other required prop: nobody else fills them in.

### Filling in

| Syntax | Meaning |
|---|---|
| `{{value}}` | A prop, always escaped. Allowed in text and in attributes. In `style`, only number and color props. Never in `<style>` or tag names. |
| `{{item.label}}`, `{{index}}`, `{{n}}` | Inside `each`: a field, the position from 0, the position from 1. |
| `each="items"` | Repeats the element for every entry of a list prop. Can be nested inside an element with `if`. |
| `if="label"`, `if="!label"`, `if="winner == index"`, `if="side != 'left'"` | Keeps the element only when true. Empty string, 0 entries, false and missing are false. |
| `class-winner="winner == index"` | Adds class `winner` when true. |
| `src="{{photo}}"` | For an `image` prop on `<img>`; becomes an `/assets/` URL. PNG, JPEG, WebP or GIF, up to 20 MB and 40 million pixels. |

### Time

Times are `"0.4s"`, `"250ms"`, `"@name"` or `"@name +0.3s"`, counted from the start of the scene. Names: every key in the scene's `at` (`@value`, `@items.0`), `@item` inside `each` (this entry's time), `@next` inside `each` (the next entry's time, or `@end`), `@start`, `@end`. If a landing time was not given, prop N lands at 0.25 s and list entries follow 0.35 s apart; that produces a warning, not an error.

| Attribute | Meaning |
|---|---|
| `in="pop"` | Entrance: `pop rise drop left right slam fade zoom blur wipe type draw`, or the name of a `@keyframes` in the template. `type` reveals text letter by letter (grapheme safe) and keeps the rest in an invisible `<span>` right after the letters, so lines do not jump and a caret can sit before it; `draw` traces an SVG stroke. |
| `at="@value"` | When it enters. Default `0s`. Before that the element is invisible but keeps its space. |
| `dur="0.4s"` | Length of the entrance. Each preset has a good default, scaled by the theme's `motion`. |
| `stagger="0.06s"` | On an element with `split="words"` or `split="letters"`: delay between the parts. `split` keeps scripts that join letters (Arabic, Devanagari) whole. |
| `out="fade"`, `until="@next"` | Exit preset (`fade fall rise zoom left right wipe`) and when it is finished. `until` defaults to `@end`. A scene's whole layer also fades out over its last 0.16 s. |
| `loop="float"` | `float pulse shake spin wiggle` between entrance and exit. |
| `on="@item"`, `off="@next"` | Has the class `on` between those times. The change is instant. |
| `count`, `count-from="0"` | Counts the first number in the text up to its value from `at`, over `dur` (default 0.6 s). Keeps separators, decimals, currency and width. |
| `tween="--p 0 {{share}}"` | Animates a numeric CSS variable from `at` over `dur`, for bars, dials and arcs: `width: calc(var(--p) * 100%)`. `ease="linear"` or `"out"` (default), `"inout"`, `"back"`. |
| `fit`, `fit="2"` | Shrinks the text until it fits its container's width in that many lines (default 1), padding included, and with several lines also the height of the layer. Never grows it. Stops at 28 px and reports a problem. A box with a background closes up around text that wraps. |
| `sfx="impact"`, `sfx-volume="0.6"` | Plays a sound when the element enters. |
| `data-allow="overlap"` | Tells the layout check that this overlap is intended. |

**Captions** replace each other back to back, often several times a second. So a caption layer has no fade at the end, and its entrance begins one frame in, which keeps it from blinking at every change. The example of a caption template shows a group of the size it is made for: unless the video file sets `maxWords` or `maxChars`, groups get as many words and characters as the example.

Plain CSS `animation` works too; it is paused and seeked like everything else and starts at the beginning of the scene. The layout check waits for finite animations that start with the class `on`, as it does for entrances.

### Not allowed (each is an error with a fix)

Scripts, event attributes, `javascript:`; `<iframe> <object> <embed> <link> <meta> <base> <form> <input> <video> <audio> <canvas> <foreignObject>`; any URL except `#fragment`, and that in CSS only for `fill` and `stroke`; `@import`, `@font-face`, `transition`, `position: fixed`, `backdrop-filter`, `mix-blend-mode` on the root (nothing is behind the overlay in Chrome); `!important`, `position: sticky`, `@media`, `<use>`, `mask`, `clip-path` and `filter` references inside an element with an id (they multiply); unknown attributes, props, classes from the engine's list used wrongly, or time names that do not exist.

### Shared look

Every shadow root gets the theme as CSS variables: `--accent --accent2 --text --ink --surface --good --bad --radius --stroke --font-display --font-body`, `--halo` (the shadow that keeps a shape visible on any footage) and `--case` (`uppercase` or `none`), the readable text colour for each surface (`--on-surface --on-accent --on-accent2 --on-good --on-bad`), the theme's colours adjusted until they are readable on `--surface` (`--accent-on-surface --accent2-on-surface --good-on-surface --bad-on-surface`), and these classes: `loud` (display type, outline, shadow), `body`, `accent`, `accent2`, `good`, `bad`, `pill`, `card`, `emoji`, `row`, `stack`, `muted`, `num` (tabular figures).

A theme is a file in `themes/`, or an object in the project. Its `look` names the built-in theme whose outlines, shadows and surfaces it uses (`themes/<look>.css`, default `bold`), so a project can bring its own colours and fonts without CSS.

## Video file

`video.html` says the same as `Project` in `src/types.ts`, in HTML. Attribute names match the type's fields.

```html
<fleece size="1080x1920" fps="30" theme="bold">
  <source name="main" src="talk.mp4" words="talk.words.json" faces="talk.faces.json"></source>

  <clip from="@w0" to="@w48.end" push="0.05"></clip>
  <clip from="82.4s" to="91s" layout="fit"></clip>

  <scene use="versus@1" from="@w12" to="@w20" left="Hotel" left_value="$400" right="Tent" right_value="$29"></scene>
  <scene use="steps@1" from="@w24" to="@w40" title="How it works">
    <item label="Think" emoji="🧠" at="@w25"></item>
    <item label="Send" emoji="📡" at="@w31"></item>
  </scene>

  <broll src="city.jpg" from="@w41" to="@w46" region="top"></broll>
  <captions style="caption-pop@1" highlight="@w12 @w31">
    <replace word="@w7" with="Kubernetes"></replace>
    <emoji word="@w33" show="🐻"></emoji>
  </captions>
  <punch at="@w12" amount="0.08"></punch>
  <music src="bed.mp3" volume="0.15" duck></music>
  <sound use="riser" at="@w10"></sound>
  <audio voice="1" sfx="0.8" loudness="-14"></audio>
  <template-file src="my-templates/wow.html"></template-file>
</fleece>
```

Self-closing tags (`<clip ... />`) are accepted. On `<scene>`, `at-value="@w14"` sets a landing time, `region`, `id`, `evidence` and `accent` are reserved, and everything else is a prop. `evidence` quotes the speech, or starts with `screen:` to describe what the footage shows. List entries are child elements: `<item>` for the template's only list prop, or an element named after the prop. Problems name the line.

- Paths of footage, words, faces, shots, subjects and templates are relative to the video file.
- `<template-file>` brings a template along; use it by the name and version it declares. It passes the same checks as the built-in ones.
- `<captions off>` turns captions off; without the tag they are on. `<audio sfx="off">` silences the sounds of templates.
- `focus` on a clip is `auto` (follow the subjects if the source has them, otherwise faces; the default), `"0.4 0.5"` (stay there) or steps like `"0 0.4 0.5, 2 0.6 0.5 1.2 cut"`: source seconds, x, y, zoom, and `cut` or `smooth`.
- A photo is a `<broll>` with `fit="auto"`: it fills the screen when that shows enough of its `subject` (`"x y width height"`, 0 to 1) and stays sharp, and otherwise stands in a blurred copy of itself. `enter` is `cut`, `slide` (with a swoosh) or `zoom` (with a whoosh); `credit` is written on it in small letters.
- `wave: { levels, color, y }` in a project draws the voice as moving bars (ten a second, one digit of loudness each) wherever no picture or scene covers the place.
- `offset` on b-roll is where to start in its file, in seconds.
- `@'word'#2` and `@w12#2` mean the second time: a word appears twice when two clips use the same footage.
- Ids like `caption-3` belong to the captions.

## Modules and what they export

Modules import only from `src/types.ts`, `src/errors.ts`, `src/nearest.ts` (suggestions for misspelled names), `src/package.ts` (files that come with the package) and the exports listed here.

### `src/template`
```ts
parseTemplate(source: string, file?: string): { template?: Template; problems: Problem[] }
expandTemplate(t: Template, input: { props: Record<string, unknown>; anchors: Record<string, number>; duration: number; where: string; scene?: string; resolveAsset?: (path: string) => string; motion?: number }): { expanded?: ExpandedScene; problems: Problem[] }
validateProps(t: Template, props: Record<string, unknown>, where: string, scene?: string): Problem[]
propsSchema(t: Template): Record<string, unknown>            // JSON Schema for one template's props
loadLibrary(dir?: string, extra?: Record<string, string>): { library: Library; problems: Problem[] }
createLibrary(templates: Template[]): Library
interface Library { get(id: string): Template | undefined; list(kind?: "scene" | "caption"): Template[] /* newest version of each */; all(): Template[] }
catalog(library: Library): string                            // compact text for a model: when to use, props, limits
```
`expandTemplate` leaves only plain HTML plus resolved, numeric data attributes for the runtime: `data-in data-at data-dur data-out data-until data-loop data-on data-off data-count data-count-from data-tween data-ease data-fit data-split data-stagger` (all times integer milliseconds from the layer start).

### `src/runtime`
```ts
buildDocument(video: ResolvedVideo, options?: { fontBase?: string; footage?: boolean }): { html: string; assets: Record<string, string> /* url path → file */ }
runtimeSource(): string                                       // script that defines globalThis.__fleece
loadTheme(theme: string | Theme | undefined): Theme
```
`src/runtime/runtime.js` is a plain browser script (checked with JSDoc types) and works both injected by the capture and inside a normal page for previews:
```ts
__fleece.ready(): Promise<{ problems: RuntimeProblem[] }>     // fonts loaded, fit applied, animations created and paused
__fleece.seek(seconds: number): void                          // synchronous, idempotent, any order
__fleece.inspect(seconds: number): RuntimeProblem[]           // overflow, cut off text, overlaps, tiny text, missing images at that time
interface RuntimeProblem { code: string; severity: "error" | "warning"; layer: string; message: string; fix: string }
```

### `src/capture`
```ts
openBrowser(options?: { chrome?: string; concurrency?: number; commandTimeoutMs?: number }): Promise<Browser>
captureOverlay(video: ResolvedVideo, out: string, options): Promise<{ frames; drawn; blank; reused; ms; problems: Problem[] }>
captureFrames(video: ResolvedVideo, seconds: number[], outDir: string, options): Promise<string[]>   // transparent PNGs
inspectLayers(video: ResolvedVideo, options): Promise<Problem[]>
findChrome(chosen?: string): { path: string; version: string } | undefined   // the path given, FLEECE_CHROME, or the newest installed
```

### `src/media` and `src/audio`
```ts
probe(path: string): Promise<ProbeInfo>
renderVideo(video: ResolvedVideo, overlay: string | undefined, soundtrack: string, out: string, options): Promise<void>
footageFrame(video: ResolvedVideo, seconds: number, out: string, options): Promise<void>   // one composited footage frame, for previews
contactSheet(frames: { path: string; label: string }[], out: string, video?: { width: number; height: number }): Promise<void>
runFfmpeg(args: string[], options): Promise<{ stderr: string }>      // options.onFrames reports progress
ffmpegVersion(): Promise<string>
mixSoundtrack(video: ResolvedVideo, out: string, options): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }>
soundFile(name: string, cacheDir: string): Promise<string>    // synthesised, deterministic WAV; a path passes through
```

`renderVideo` defaults to x264 at `crf` 17. It starts from `superfast` and keeps macroblock trees, adaptive quantization, deblocking, scene-cut detection, CABAC and ten frames of lookahead. Through CRF 21 it uses whole-pixel motion search and predicts only from earlier frames to save CPU. Simple weighted prediction helps during fades. Talking heads in particular can take more bytes. The default uses `qcomp=0.45` and `aq-strength=0.75` to limit that increase. Higher CRF values and explicit presets keep the two B-frames and skip these two adjustments.

Up to 1080p the default splits the thread budget 2:1:1 across decoding, filtering and encoding, rounding up per stage. The three stages run at once. Larger pictures and explicit presets keep the per-stage budget.

### `src/project` and `src/layout`
```ts
parseVideoHtml(source: string, file?: string): ParsedVideo       // { project?, problems, locate? }; locate adds the line to a place in the project
loadProject(path: string, roots?: string[]): Promise<ParsedVideo> // .html or .json, relative paths made absolute; nothing outside `roots` is opened
projectSchema(): object                                           // JSON Schema of project.json, from the same checks as validateProject
validateProject(input: unknown): { project?: Project; problems: Problem[] }
resolveProject(project: Project, context: { library: Library; probes: Record<string, ProbeInfo>; strict?: boolean; mediaRoots?: string[]; maxDuration?: number }): ResolveResult
createStage(project, context): Stage                              // for editors: everything that does not depend on the scenes
resolveScene(item, stage, others?) / resolveCaptions(stage, scenes)
createTimeline(project, probes, maxDuration?): Timeline     // words on the output timeline, time expressions, source ↔ output
```

### `src/analyze` and `src/director`
```ts
detectShots(path: string, options?): Promise<Shot[]>
detectFaces(path: string, options?): Promise<FaceSample[]>    // optional: needs onnxruntime-node and the YuNet model
importWords(json: unknown): Word[]                            // AssemblyAI, Whisper, Deepgram, YouTube json3 or Fleece's own
checkFacts(project: Project, library: Library): Problem[]
looks(timeline: Timeline, project: Project, most?: number): number[]   // moments to show planVideo: every shot, about one picture a second
planVideo({ project, library, probes?, frames?, moments?, headline?, context?, style?, signal? }, model: Model): Promise<{ project: Project; problems: Problem[]; dropped: string[]; usage }>
pickPictures(wishes, model: Model, signal?): Promise<{ picked: { id; index; subject }[]; usage }>   // which found photo is the right one, if any
tighten({ words, title?, context?, signal? }, model: Model): Promise<{ cuts: { from; to }[]; removed; usage }>   // word numbers a viewer would not miss
reviewVideo({ project, frames, probes?, context?, signal? }, model: Model): Promise<{ score: number; defects: Defect[]; usage }>
anthropicModel({ apiKey, model }): Model
chatModel({ apiKey, model, baseUrl?, effort? }): Model    // OpenRouter, OpenAI and others with a Chat Completions API
commandModel(command: string, args?: string[]): Model          // any program: request as JSON on stdin, answer as JSON on stdout
type Model = (request: ModelRequest, signal?: AbortSignal) => Promise<ModelReply>
```

`planVideo` returns the project with scenes, coloured caption words and punches, and with what only the pictures and the notes can tell: `subjects` for the crop, and misheard names corrected in `captions.replace`. A correction has to look like the word it replaces; the model cannot rewrite what was said. The pictures show the whole frame of the source, because the crop is what the model decides about. `moments` says which second each numbered picture shows. With `extras` it also returns `pictures`: photos to look for, each with its words, what it has to show, searches and Wikipedia articles. Fleece never goes looking itself; the caller does, has `pickPictures` choose, and adds the files to `media`. The model does not choose regions: it sees neither the crop nor the captions. `headline` is an opening that is already written: it is shown word for word, and "" means none. Where every clip has the layout "fit", as in SupoClip, nothing is asked about the crop.

### `src/engine` and `src/index.ts`
```ts
const fleece = await createFleece({ concurrency, threads, cacheDir, chrome, mediaRoots, maxDuration, templatesDir });   // all optional
await fleece.check(input);                         // { ok, duration, frames, problems, dropped }; nothing is made
await fleece.preview(input, "sheet.jpg", { at });  // contact sheet of finished frames
await fleece.frames(input, [1.5], "frames/");      // single finished frames in full size
await fleece.render(input, "video.mp4", { strict, signal, onProgress, crf, preset, timeoutMs });
await fleece.plan(input, model, { context, style, headline, signal });
await fleece.review(input, model, { context, signal });
await fleece.close();
```
`input` is the path of `video.html` or `project.json`, or a `Project`. Chrome starts with the first job that needs it and stays warm until `close`. `render` returns `{ out, frames, duration, dropped, problems, timings, loudness, versions }`; it writes next to `out` under a temporary name and renames at the end, and leaves nothing behind when it fails or is aborted. Set `mediaRoots` whenever a project comes from someone else. `maxDuration` is 900 seconds unless set.

No output may be a file the video is made from, under whatever name or link; that is `output-is-source`. A `signal` stops every job at any point, also while it waits for a Chrome or a model. When several jobs share an engine, a long one gives its Chromes back between two stretches, so the others get their turn; `timeoutMs` counts from the moment a job has its first Chrome.

A process that ends by SIGINT or SIGTERM takes its Chromes, FFmpegs, scratch folders and half-written outputs with it (`src/cleanup.ts`). A program that handles those signals itself should abort its jobs and close the engine.

`src/engine/prepare.ts` is what all of them share: load, probe, resolve, check facts, look at the layout, leave out what is faulty.

### `src/cli`
`fleece check | preview | render | tighten | plan | pick | review | analyze | words | templates | new template | schema | doctor`. `--json` prints one object on stdout: `ok`, the result, and `problems`. Without it, problems go to stderr. The exit code is 1 when the command failed; `check` also returns 1 for any error it finds, while `render` and `preview` return 0 when they made something, even if scenes were left out.

## Package

`node scripts/build.ts` writes `dist/`: the compiled code and, beside it, every file the engine reads at run time (`runtime.js`, `base.css`, templates, themes, fonts, models) and a `package.json` that marks the root. A copy of `dist/` works anywhere Node finds `css-tree`, `parse5` and, for faces, `onnxruntime-node`. From the source tree everything runs without a build.

`node scripts/lock-templates.ts` records new templates in `templates.lock.json`; `--unreleased name@1` accepts a change to a template that no video uses yet.

## Tests

`tests/unit` needs only Node. `tests/render` draws and encodes for real; every file can run on its own. `tests/render/golden.test.ts` compares each template's example with a reference picture in `tests/fixtures/golden`, and looks at all of them in 16:9 for text that is too small. After a change that is meant to be seen, make new pictures and look at them:

```bash
FLEECE_GOLDEN=write node --test tests/render/golden.test.ts
```
