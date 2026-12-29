# Fleece

SupoClip's own video engine. It turns footage, a transcript and a few HTML scenes into a finished vertical video: footage that follows faces, captions, animated scenes that land on spoken words, sounds and music, in one render.

You need Node 22.18 or newer, FFmpeg 6.1 or newer, and `chrome-headless-shell`:

```bash
npx @puppeteer/browsers install chrome-headless-shell@stable --path ~/.cache/puppeteer
fleece doctor        # says what is missing, and makes a test video
```

## A first video

```bash
fleece words transcript.json -o talk.words.json    # AssemblyAI, Whisper, Deepgram or YouTube
fleece analyze talk.mp4                            # shots and faces
```

```html
<!-- video.html -->
<fleece size="1080x1920" theme="bold">
  <source src="talk.mp4" words="talk.words.json" shots="talk.shots.json" faces="talk.faces.json" />
  <clip from="@w0" to="@w48.end" push="0.05" />
  <scene use="versus@1" from="@w12" to="@w20" left="Hotel" left_value="$400" right="Tent" right_value="$29" at-left_value="@w13" at-right_value="@w17" />
  <captions style="caption-pop@1" />
</fleece>
```

```bash
fleece check video.html      # every problem comes with its fix
fleece preview video.html    # contact sheet
fleece render video.html     # video.mp4
```

To put a logo above the captions, use `fleece render video.html --logo mark.png --logo-at 40,60`. Supply a PNG at its final size and opacity. The coordinates are its top left in output pixels. Add `--logo-cycle 3,2` to alternate three seconds on and two seconds off. Branding applies only to that export.

With an OpenAI key in `FLEECE_MODEL_KEY`, `fleece plan video.html --model gpt-6-luna --model-url https://api.openai.com/v1` has a model choose and time the scenes for well under a cent. SupoClip does it this way: `backend/src/media/fleece.py` hands Fleece a finished base picture and gets one layer of captions, title and scenes back.

`fleece templates` lists the scenes, `fleece templates try versus@1` shows one, and `fleece new template wow` starts your own.

## From code

```ts
import { createFleece } from "@supoclip/fleece";

const fleece = await createFleece({ concurrency: 2, threads: 4, mediaRoots: ["/data/job-1"] });
const { dropped, problems } = await fleece.render("/data/job-1/video.html", "/data/job-1/video.mp4");
await fleece.close();
```

Set `mediaRoots` whenever a project comes from someone else, and give the machine or container a memory limit. On the command line that is `--media-root`.

`docs/design.md` in the repository explains the template language, the video file and how the engine works. `docs/deploy.md` is about servers and containers: memory, time limits, stopping, Chrome's sandbox.

## Development

```bash
pnpm install
pnpm fleece doctor       # runs from source, no build
pnpm check               # types and unit tests
pnpm test:render         # tests that need Chrome and FFmpeg
pnpm build               # dist/
FLEECE_GOLDEN=write node --test tests/render/golden.test.ts    # new reference pictures; look at them
```

## Licence

Fleece is proprietary and may only be used inside SupoClip: see [LICENSE](LICENSE). The fonts, models and packages it uses have their own licences, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
