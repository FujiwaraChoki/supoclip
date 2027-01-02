# Changelog

What changed in SupoClip for people using the product. Newest dates are first.

Add a line here when a pull request changes something a user can see. Use **New**, **Improved**, **Fixed**, or **Under the hood**, describe the change in plain language, and link the pull request. Skip internal-only work, or fold it into one **Under the hood** line. Do not include customer names, email addresses, user IDs, or anything else private.

## 2027-01-01

- **New:** Compare five AI clippers for 2027, explore self-hosted alternatives, plan a week of Shorts and see what your free first clip includes. ([#870](https://github.com/FujiwaraChoki/supoclip/pull/870), [2027 guide](https://www.supoclip.com/blog/best-ai-clipper-2027), [GitHub alternatives](https://www.supoclip.com/blog/open-source-opusclip-alternatives), [Shorts planner](https://www.supoclip.com/youtube-shorts-planner), [Free preview](https://www.supoclip.com/free-ai-clipper-no-watermark))

## 2026-12-31

- **New:** We're testing a new home page. Some visitors see a real podcast episode cut into finished clips, everything SupoClip can make from one video, and can sign up without leaving the page. ([#869](https://github.com/FujiwaraChoki/supoclip/pull/869))

## 2026-12-30

- **Fixed:** If you once opened a checkout or had a subscription that ended, subscribing again on the website now opens the current checkout, with the right prices and tax for your country. Running subscriptions don't change. ([#862](https://github.com/FujiwaraChoki/supoclip/pull/862))
- **New:** On Creator, you can now clip all of a long video you upload, not just one part of it. Add a file over your per-video limit and choose **Clip all**: SupoClip splits it into parts of about an hour and clips them one after another, as it already does for long links. You see how many minutes it uses before the upload starts. ([#864](https://github.com/FujiwaraChoki/supoclip/pull/864))
- **Fixed:** SupoClip checks vertical clips for missing cameras, duplicated panels and other framing problems. It can retry a clip once and lower its score if the problem remains. ([#868](https://github.com/FujiwaraChoki/supoclip/pull/868))
- **Improved:** Gaming highlights favor chat exchanges, reactions and jokes that reach a payoff. SupoClip can return fewer clips when a stream has fewer strong moments. ([#867](https://github.com/FujiwaraChoki/supoclip/pull/867))
- **Fixed:** Split-screen gaming clips keep the streamer above the game through menus and cutscenes. When there’s no camera, SupoClip can show a single view of the action. ([#866](https://github.com/FujiwaraChoki/supoclip/pull/866))
- **Fixed:** Opening titles move out of the way when a face crosses the frame. If there’s no clear spot, the title ends early or stays hidden. ([#865](https://github.com/FujiwaraChoki/supoclip/pull/865))

## 2026-12-29

- **Improved:** When your account has Fleece, every new clip is made with it, also with a preset saved before you had it, and wherever you start it: on the website, in Chat, in the apps or through an AI app. The **Off** choice is gone; pick **Subtle**, **Bold** or **Max**. ([#860](https://github.com/FujiwaraChoki/supoclip/pull/860))
- **New:** Claude, ChatGPT and other AI apps connected to SupoClip can now do nearly everything the website does: edit a clip in words, change captions, cuts and effects, make and correct presets, upload videos and logos, learn your style, and schedule or publish posts. Paying, signing in and connecting social accounts stay on the website. If you're connected already, your app may ask you to reload its SupoClip tools. ([#859](https://github.com/FujiwaraChoki/supoclip/pull/859))
- **Improved:** Clips made through a connected AI app now use SupoClip's own engine when your account has it, like clips made on the website. ([#859](https://github.com/FujiwaraChoki/supoclip/pull/859))
- **Improved:** Downloads through a connected AI app now give you a link to the video. ([#859](https://github.com/FujiwaraChoki/supoclip/pull/859))
- **Improved:** When your account gets Fleece, the introduction now opens with its launch film. Choose **Watch the film** to play it right there, or **See the difference** to compare the same video made both ways. ([#857](https://github.com/FujiwaraChoki/supoclip/pull/857))
- **Under the hood:** With push dispatch enabled, new clip jobs can go straight to an available worker when the main renderer is busy. ([#856](https://github.com/FujiwaraChoki/supoclip/pull/856))
- **New:** SupoClip can learn your style from clips you've already made. Under **Presets**, choose **Learn from your clips**, add 3 to 20 finished clips or let your own AI agent find and upload them, and get a preset for each style you use, next to one of your clips. Rename them, or say what isn't right and AI corrects it. This is for chosen accounts for now. ([#795](https://github.com/FujiwaraChoki/supoclip/pull/795))
- **New:** Edit a preset with a live preview: its name, logo, framing, cuts and length, and for learned presets the captions and title too. Edit and delete are now right beside each preset. ([#795](https://github.com/FujiwaraChoki/supoclip/pull/795))
- **Under the hood:** Fleece uses less CPU to plan and render clips. It adds your logo in the final pass and avoids compressing audio twice after the last fade. Some clips, especially interviews, can produce larger files. ([#792](https://github.com/FujiwaraChoki/supoclip/pull/792))
- **Fixed:** In Fleece projects that lower the music while someone speaks, the music no longer cuts off early at the end of a clip. ([#846](https://github.com/FujiwaraChoki/supoclip/pull/846))
- **New:** If you joined before the web redesign, you’ll see a one-time invitation to watch a short film about the new SupoClip. Choose **Watch Video** to play it or **Done** to skip it. ([#798](https://github.com/FujiwaraChoki/supoclip/pull/798))
- **Improved:** Fleece has no switch. When your account has it, SupoClip simply uses it for every clip with edits. ([#789](https://github.com/FujiwaraChoki/supoclip/pull/789))
- **Improved:** The desktop app now uses the same icons as the web app, guides you through your first project and helps you set up your own server. You can compare plans, use presets, edit and share clips, schedule posts and see how they perform. ([#796](https://github.com/FujiwaraChoki/supoclip/pull/796))
- **New:** Fleece, SupoClip's own video engine, for chosen accounts. It cuts a moment into a story, frames what matters, and adds titles, captions, pictures and sounds that land on the words. When your account gets it, a short tour shows what it does the next time you open SupoClip, and new clips are made with it. Self-hosted servers can use it too, with an image built for it. ([#787](https://github.com/FujiwaraChoki/supoclip/pull/787))
- **New:** Admins choose who gets Fleece, one account at a time, in the Users panel of `/admin`. ([#787](https://github.com/FujiwaraChoki/supoclip/pull/787))

## 2026-12-28

- **Improved:** The app is simpler and easier to read. Workflows now sit inside the box where you paste a link, pages have fewer lines and less text, and SupoClip has its own icons. ([#785](https://github.com/FujiwaraChoki/supoclip/pull/785))
- **New:** Save a preset for each show. Pick your captions, framing, clip length and other settings, add the show's logo, and save them under a name. Choose the preset for the next episode and every clip comes out with the same look, with the logo where you put it. Drag the logo anywhere in the preview and choose whether it stays visible or appears at regular intervals. In a team, everyone can use the same presets. You can move, resize or turn off the logo on any clip in the clip studio, and use presets from the API and the MCP server too. ([#786](https://github.com/FujiwaraChoki/supoclip/pull/786))
- **New:** The desktop app updates itself. It downloads a new version in the background, and **Restart** at the bottom left installs it. If you have 0.1.0, download the app once more from [/downloads](https://www.supoclip.com/downloads). ([#783](https://github.com/FujiwaraChoki/supoclip/pull/783))
- **New:** AI assistants can read SupoClip's public pages as plain text. Add `.md` to a page's address, or start at [/llms.txt](https://www.supoclip.com/llms.txt). ([#784](https://github.com/FujiwaraChoki/supoclip/pull/784))
- **Improved:** The guide to open-source OpusClip alternatives now compares SupoClip with AutoClip, OpenShorts, Clipsmith, FunClip and Clips AI, including what each license allows. ([#784](https://github.com/FujiwaraChoki/supoclip/pull/784))
- **Fixed:** Addresses that don't exist now show "Page not found" to search engines too. ([#784](https://github.com/FujiwaraChoki/supoclip/pull/784))
- **New:** Download the desktop app for Mac, Windows or Linux at [/downloads](https://www.supoclip.com/downloads). It is still an early alpha. When the app changes, a new version is there the next day. ([#781](https://github.com/FujiwaraChoki/supoclip/pull/781))
- **Fixed:** Dynamic edits no longer put a song over a video that already has music or an audience laughing and clapping. They also add none when nothing in the clip says what mood it is in, so a quiet scene no longer gets an upbeat track. You can still pick a mood yourself. ([#779](https://github.com/FujiwaraChoki/supoclip/pull/779))
- **New:** SupoClip has a desktop app for Mac, Windows and Linux, as an early alpha. Paste a link or drop in a video, then play your clips, save them or drag them into another app. You sign in through your browser, and Agents & API lists every signed-in computer so you can sign it out. It works with your own server too. For now you [build it from source](https://github.com/FujiwaraChoki/supoclip/blob/main/desktop/README.md). ([#775](https://github.com/FujiwaraChoki/supoclip/pull/775))
- **Improved:** When you generate Highlights from more than an hour of recorded video and the clips total less than 10% of the time processed, only 75% of that time counts toward your allowance, rounded up to the minute. ([#772](https://github.com/FujiwaraChoki/supoclip/pull/772))
- **Fixed:** Docker Compose now passes the Pexels key from the root .env file to the API and workers. Select “Prefer saved” in Admin to keep using a saved key. ([#771](https://github.com/FujiwaraChoki/supoclip/pull/771))
- **New:** Self-hosted installations can choose Pixabay or Pexels for automatic B-roll and editor searches. ([#771](https://github.com/FujiwaraChoki/supoclip/pull/771))
- **Improved:** Self-hosted installs now use the production frontend by default. The startup script waits for services to be healthy before showing the app link. ([#770](https://github.com/FujiwaraChoki/supoclip/pull/770))
- **Fixed:** Sign-in works on self-hosted ARM64 installations using the production frontend image. ([#549](https://github.com/FujiwaraChoki/supoclip/pull/549))
- **New:** Plan podcast Shorts, organize work for five clients, automate weekly submissions and measure editing time per approved clip. ([#766](https://github.com/FujiwaraChoki/supoclip/pull/766))
- **Improved:** Compare SupoClip and OpusClip with a single interview, two example clips and a checklist for recording edits and processing time. ([#767](https://github.com/FujiwaraChoki/supoclip/pull/767))
- **New:** Self-hosters can run `./update.sh` to back up PostgreSQL, update SupoClip and check that services are healthy. Run `./update.sh --check` to preview changes. ([#774](https://github.com/FujiwaraChoki/supoclip/pull/774))

## 2026-12-27

- **Fixed:** The Creator Program application form now appears for eligible creators even when their device clock is slow. ([#765](https://github.com/FujiwaraChoki/supoclip/pull/765))

## 2026-12-26

- **Improved:** Home is now just for making clips, and your agent has its own **Chat** tab in the sidebar (on phones, the icon at the top). All your chats and everything it remembers came along. If you used the agent before, SupoClip shows you once where it went. ([#761](https://github.com/FujiwaraChoki/supoclip/pull/761))
- **New:** Admins can suspend an account that abuses SupoClip and lift the suspension later. Suspended people are signed out, told by email and pointed to support; nothing they made is deleted. ([#758](https://github.com/FujiwaraChoki/supoclip/pull/758))
- **Improved:** Free previews no longer work with temporary email addresses. Change your email in Settings to get yours; private relay addresses from Apple, DuckDuckGo, Firefox and similar services still work. ([#759](https://github.com/FujiwaraChoki/supoclip/pull/759))
- **Improved:** Up to three accounts per network can make a free preview each day. Trying a failed preview again does not count twice. ([#760](https://github.com/FujiwaraChoki/supoclip/pull/760))
- **Improved:** The free preview is now one per inbox. Deleting your account and signing up again, or adding dots or a +tag to the same address, no longer gives another. To do this we keep a scrambled code of the address, not the address itself, for up to a year; the privacy policy explains it. ([#763](https://github.com/FujiwaraChoki/supoclip/pull/763))

## 2026-12-25

- **New:** Creators can apply through a registered company and use its registration country for Stripe payout eligibility while keeping their own residence separate. ([#756](https://github.com/FujiwaraChoki/supoclip/pull/756))
- **New:** Admins can give a person temporary Pro or Creator access or schedule Team access for an existing workspace. Access ends automatically without a charge. ([#757](https://github.com/FujiwaraChoki/supoclip/pull/757))

## 2026-12-24

- **New:** You can now clip only part of any video, not just ones over your plan's limit. Add a link or a file, switch on "Clip only part of this video" and pick the start and end. Only that part counts toward your minutes. ([#755](https://github.com/FujiwaraChoki/supoclip/pull/755))

## 2026-12-23

- **Fixed:** Cancelling your subscription in Settings works again for subscribers whose billing we moved to our new Stripe account. ([#753](https://github.com/FujiwaraChoki/supoclip/pull/753))
- **Fixed:** Your video link stays in the box when you go to checkout and come back, whether you upgraded or changed your mind. The upgrade button also works again after you press Back. ([#753](https://github.com/FujiwaraChoki/supoclip/pull/753))

## 2026-12-22

- **New:** We're testing a shorter home page. Some visitors can paste a video link at the top and compare the original video with the finished clip before they sign up. ([#752](https://github.com/FujiwaraChoki/supoclip/pull/752))

## 2026-12-21

- **Fixed:** Vertical clips follow people when the camera moves, instead of resting on a wall or a picture behind them. ([#750](https://github.com/FujiwaraChoki/supoclip/pull/750))
- **Fixed:** Opening titles stay off people's faces in every clip format, including stacked speakers, close-ups and clips with dynamic edits. ([#746](https://github.com/FujiwaraChoki/supoclip/pull/746))
- **Fixed:** Vertical clips keep people in frame when they appear only briefly or when the video cuts between two dark shots. ([#749](https://github.com/FujiwaraChoki/supoclip/pull/749))
- **Fixed:** Captions and titles with dynamic edits now show Tamil, Malayalam, Gujarati, Bengali, Telugu, Hebrew and other scripts that appeared as empty boxes. Hindi words stay whole in animated captions, and Arabic and Hebrew lines start on the right, also in Clip Studio's preview. ([#745](https://github.com/FujiwaraChoki/supoclip/pull/745))
- **Fixed:** Captions and titles in Hindi, Tamil, Malayalam, Gujarati and other Indian languages now have their vowel signs in the right place, and Arabic and Urdu no longer show as empty boxes. Wide lines in these languages stay inside the frame. ([#743](https://github.com/FujiwaraChoki/supoclip/pull/743))
- **Fixed:** Captions no longer split a word in two ("WH ERE'S") when the transcript mislabels its language or speaker, or puts a pause inside it. ([#741](https://github.com/FujiwaraChoki/supoclip/pull/741))
- **Improved:** Clips that switch between speakers or full-frame content skip hidden layers during rendering and cut cleanly between shots. ([#740](https://github.com/FujiwaraChoki/supoclip/pull/740))
- **Fixed:** Chinese, Japanese and Thai captions no longer have a space between every character, in finished clips, in Clip Studio and in the clip's text. ([#742](https://github.com/FujiwaraChoki/supoclip/pull/742))
- **Fixed:** Videos that already have captions no longer get a second layer on top. Captions the vertical crop would cut in half are painted out, and yours take their place. ([#748](https://github.com/FujiwaraChoki/supoclip/pull/748))
- **Fixed:** Vertical clips from videos with their own subtitles no longer show streaks across the bottom of the picture. Only the subtitle lines are painted out, and only while they are on screen. ([#747](https://github.com/FujiwaraChoki/supoclip/pull/747))

## 2026-12-20

- **New:** Three guides help you compare SupoClip with Klap for podcast clips, plan webinar edits around Vizard’s free project expiry, and check where your files go when you self-host. ([#716](https://github.com/FujiwaraChoki/supoclip/pull/716))

## 2026-12-19

- **Fixed:** The upgrade dialog now labels monthly estimates for yearly plans as billed yearly. If you pay yearly for Pro, Settings shows the yearly Creator price when you upgrade. ([#714](https://github.com/FujiwaraChoki/supoclip/pull/714))

## 2026-12-18

- **Fixed:** Clip Studio clears captions during long pauses. Fixing a flash of another shot at the start or end of a clip no longer makes the audio louder when you open it in Studio. ([#713](https://github.com/FujiwaraChoki/supoclip/pull/713))
- **Improved:** Clip Studio now offers manual reframing when a generated layout cannot move, explains trim limits and lets you update the clip before leaving. ([#712](https://github.com/FujiwaraChoki/supoclip/pull/712))
- **Fixed:** Opening titles move clear of faces, and captions on stacked interviews stay between the speakers. Edited captions clear during long pauses. ([#711](https://github.com/FujiwaraChoki/supoclip/pull/711))
- **Fixed:** Highlights favor complete exchanges over scattered remarks. When the transcript yields no pick, SupoClip can find action past the opening logos. It also checks titles against what the clip says. ([#710](https://github.com/FujiwaraChoki/supoclip/pull/710))
- **Fixed:** Vertical streams uploaded with black side bars keep their original layout. Gameplay clips leave more room for the action when moving maps and scoreboards into view. ([#709](https://github.com/FujiwaraChoki/supoclip/pull/709))
- **Fixed:** Vertical clips keep speakers in frame against dark backgrounds and switch crops when the camera cuts. Two people on the same side of a shot no longer appear twice in a stacked view. ([#708](https://github.com/FujiwaraChoki/supoclip/pull/708))
- **Fixed:** Highlights from videos downloaded in sections skip incomplete opening and closing sentences when enough of the selected moment remains. ([#707](https://github.com/FujiwaraChoki/supoclip/pull/707))
- **Fixed:** Highlights from videos and streams downloaded in sections could start or end with footage from a different part of the source. ([#706](https://github.com/FujiwaraChoki/supoclip/pull/706))
- **Fixed:** Generations that stall when a worker stops are now automatically marked failed and have their unused minutes refunded, even if you close the tab. ([#705](https://github.com/FujiwaraChoki/supoclip/pull/705))
- **Fixed:** Submitting a Twitch clip link now preserves the entire clip with captions and reframing instead of trimming the beginning or end. ([#705](https://github.com/FujiwaraChoki/supoclip/pull/705))
- **Fixed:** On-screen hook titles now stay in the spoken language of the video instead of drifting into English on non-English clips. ([#705](https://github.com/FujiwaraChoki/supoclip/pull/705))
- **Fixed:** Usage counters in the account menu and Settings now clearly label minutes **used** so remaining minutes are not confused with used minutes. ([#705](https://github.com/FujiwaraChoki/supoclip/pull/705))
- **Improved:** Publishing to a YouTube channel that has reached YouTube's daily upload cap now explains the limit clearly and advises waiting 24 hours before retrying. ([#705](https://github.com/FujiwaraChoki/supoclip/pull/705))

## 2026-12-15

- **Improved:** Clip Studio and the project library feel dramatically snappier during editing and browsing: long transcripts virtualize off-screen word rows, the timeline draws audio waveforms as compact SVG paths and isolates playhead movement from static tracks, paused previews stop spinning idle 60 fps canvas loops and skip redundant video redraws on caption/text edits, rapid slider drags and typing coalesce local draft caching, and large project libraries use O(1) selection lookups with progressive viewport rendering. ([#698](https://github.com/FujiwaraChoki/supoclip/pull/698))

- **Fixed:** **Save to clip** in Clip Studio works again. Saving an edited video back to its clip failed with an error before it started, so the clip kept its old version; the edit now saves. Pressing it again while a save is still running no longer starts a second save. ([#647](https://github.com/FujiwaraChoki/supoclip/pull/647))
- **Improved:** Clip generation finishes substantially faster while preserving crisp picture quality: single-pass direct rendering now stays active even when automatic gaming layout detection is enabled, non-gaming and single-speaker clips skip redundant face and motion passes, slow zooms and motion pans run on faster multi-threaded filters with clean `superfast` CRF 21 + `bicubic` quality defaults, 4K and HDR uploads avoid lengthy full-file pre-transcodes by scaling and tone-mapping per clip, transcription demuxes AAC/MP3 tracks without re-encoding, YouTube downloads reuse video metadata and transfer streams in parallel, and AI clip selection returns compact grounded spans with prompt caching. ([main](https://github.com/FujiwaraChoki/supoclip/commits/main))

## 2026-12-13

- **Improved:** Vertical clips follow speakers and moving subjects more smoothly through slow pans and stops. When a presenter stands beside a diagram, both can stay in view. ([#692](https://github.com/FujiwaraChoki/supoclip/pull/692))

- **Improved:** When a YouTube video is available only in certain countries, SupoClip can try up to three other countries where YouTube allows playback. ([#688](https://github.com/FujiwaraChoki/supoclip/pull/688))

## 2026-12-12

- **New:** Press M in the editor and move the playhead to select a range across cuts. Remove the selection or keep just that part in one undoable edit. Use Up and Down to jump between cuts, or Home and End to reach the start and end. ([#686](https://github.com/FujiwaraChoki/supoclip/pull/686))
- **Fixed:** Frame stepping and one-second jumps follow the edited sequence even when footage repeats or changes order. Playback continues if the source video ends before the last segment. Press Escape to cancel a trim value while typing. ([#686](https://github.com/FujiwaraChoki/supoclip/pull/686))
- **Fixed:** Clearing saved browser backups no longer recreates a saved copy of the open clip. Unsaved drafts stay on your device. ([#686](https://github.com/FujiwaraChoki/supoclip/pull/686))

## 2026-12-11

- **New:** Cancelling in Settings takes three short steps: tell us why you’re leaving, review one offer that fits your plan (yearly savings or Creator) when there is one, then confirm with a summary of how long your paid access lasts. Your answer stays in place if you go back, close the window or a request fails. ([#685](https://github.com/FujiwaraChoki/supoclip/pull/685))
- **Fixed:** Settings lets you retry when preferences fail to load and shows the controls once your saved values are available. ([#683](https://github.com/FujiwaraChoki/supoclip/pull/683))
- **Fixed:** Applying project settings keeps existing highlights and scheduled posts intact, even when a render fails. Caption and effects edits also keep the full clip when only part of the YouTube source is cached. ([#681](https://github.com/FujiwaraChoki/supoclip/pull/681))
- **Improved:** YouTube projects skip unrelated cached footage and fetch separate video sections two at a time. ([#678](https://github.com/FujiwaraChoki/supoclip/pull/678))
- **Fixed:** YouTube clip generation now retries with a fresh connection when YouTube flags a download session with a bot check, and automatically avoids getting stuck on an unavailable backup download route across retries. ([#675](https://github.com/FujiwaraChoki/supoclip/pull/675))
- **Improved:** Resuming a YouTube highlight project with saved cuts and word timings can skip the audio download. Larger batches give the first clip a head start. ([#679](https://github.com/FujiwaraChoki/supoclip/pull/679))
- **Fixed:** Changing transcription provider, language or model now refreshes the transcript and clip analysis while keeping the source video available for editing. ([#684](https://github.com/FujiwaraChoki/supoclip/pull/684))
- **Fixed:** Overlapping publishing checks no longer send duplicate emails, and a failed email lookup no longer interrupts publishing for other posts. ([#682](https://github.com/FujiwaraChoki/supoclip/pull/682))

- **Improved:** Returning to the home page starts loading your usual workspace sooner. Project progress refreshes when the connection returns. ([#680](https://github.com/FujiwaraChoki/supoclip/pull/680))

## 2026-12-09

- **Improved:** Vertical clip framing analyzes videos much faster by decoding each clip once with fast analysis settings into a bounded in-memory frame pack shared across letterbox detection, face tracking, call-split, facing probes, and downstream OCR checks, capping decoder threads on short edge-shot probes, scoping dense interview face sampling to two-shot segments, verifying candidate hard cuts on narrow local windows, running face detection at 320px with intra-shot adaptive striding, and speeding up scene-context analysis while keeping framing quality intact. ([#660](https://github.com/FujiwaraChoki/supoclip/pull/660))
- **Improved:** Project and library pages now load lightweight poster thumbnails instead of downloading full clip videos up front, streaming video previews only when you hover or play a clip. ([#661](https://github.com/FujiwaraChoki/supoclip/pull/661))
- **Improved:** Clip rendering and preview generation finish significantly faster. Each clip now writes a compact WebP poster thumbnail in the same single render pass (also reused immediately for completion emails), pre-render layout and caption checks run in parallel, batch clip renders run concurrently without a redundant second pass on 720p exports, and H.264 encoding uses faster single-pass settings that also shrink output file sizes. ([#663](https://github.com/FujiwaraChoki/supoclip/pull/663))
- **Improved:** App pages download less than half as much initial HTML by sending only the translation strings each route needs, lazy-loading onboarding and tour overlays, enabling modern AVIF/WebP image formats and package import optimization, and caching static media assets. ([#666](https://github.com/FujiwaraChoki/supoclip/pull/666))
- **Improved:** Long videos move from upload or link to ready clips faster: audio energy peak analysis now runs up to 10× faster in the background alongside transcription, fresh uploads copy to durable storage while transcription runs instead of blocking it, word-timing sidecars upload in parallel with AI analysis, clip edge review and dynamic FX planning run concurrently across kept clips, and repeated AI analysis prompts reuse cached instructions. ([#668](https://github.com/FujiwaraChoki/supoclip/pull/668))
- **Improved:** Clip edge listening (`edge_listen`), sentence boundary settling (`sentence_bounds`), and gap activity checks run orders of magnitude faster without losing cut accuracy: compact source audio is decoded single-flight to 16 kHz PCM once per video and shared across every edge and quiet-gap check, clean pauses skip re-alignment immediately, ambiguous and run-on word boundaries snap directly to sub-millisecond acoustic speech onsets/offsets and energy valleys on the cached PCM envelope (with full CPU Whisper still available via `EDGE_LISTEN_WHISPER=1` or `CLIP_EDGE_LISTEN=on`, backed by encoder memoization and a bounded worker pool), and gap checks decode with bounded threading. ([#669](https://github.com/FujiwaraChoki/supoclip/pull/669))
- **Improved:** Multi-clip YouTube processing, transcript lookups, B-roll fetching, and media storage operations run faster with less redundant work: cached YouTube sections now stitch without re-encoding video when whole pieces are reused, transcript sidecars are cached in memory per file revision instead of re-parsed on every clip, remote YouTube cache downloads and dual-store storage operations run in parallel, and Pexels B-roll requests reuse pooled connections. ([#670](https://github.com/FujiwaraChoki/supoclip/pull/670))
- **Improved:** Clip cards, project library covers, and shared links now have lightweight WebP poster thumbnails cached with `ETag` / `304`, and live generation progress streams send compact, deduplicated updates so pages load much faster over slow or metered connections. ([#662](https://github.com/FujiwaraChoki/supoclip/pull/662))
- **Improved:** Reading on-screen text, burned-in captions, and visual suitability runs much faster: local OCR runs in-process at 640w for full-frame reads (1280w for narrow subtitle strips) without starting subprocesses, single-flights on shared `ClipFramePack` frames without extra `VideoCapture` opens, exits after a 4-frame check on consistent burned-in captions or clean clips, vectorizes glyph scans, and shares a single keyframe-only visual strip across candidate segment suitability and interruption-notice checks. What is read and how clips are framed stay the same. ([#667](https://github.com/FujiwaraChoki/supoclip/pull/667))
- **Improved:** Project lists, task pages, shared links, and Clip Studio load and refresh faster while using a fraction of the network bandwidth. API responses now compress with Brotli or GZip, skip resending unchanged data via `ETag` / `304 Not Modified`, load clip metadata in parallel, and read only the columns needed for task listings. ([#658](https://github.com/FujiwaraChoki/supoclip/pull/658))
- **Improved:** Custom and bundled caption fonts now stream with `ETag` / `304 Not Modified` caching instead of re-downloading on every reload, and Clip Studio asset lists, social publishing status, live sessions, and billing summaries skip resending unchanged data. ([#664](https://github.com/FujiwaraChoki/supoclip/pull/664))
- **Improved:** Task pages load faster and stay responsive while clips are rendering by reusing clips from the main task response, pausing background polling while live updates are streaming or tabs are hidden, deferring restyle and publish metadata until opened, and avoiding full clip-grid re-renders on progress ticks. ([#665](https://github.com/FujiwaraChoki/supoclip/pull/665))
- **Improved:** AI clip selection and multi-clip rendering finish faster: highlight analysis and edge-review system prompts are now 2–3.5× smaller without changing selection rules, and high-core workers automatically render up to 8 clips at once so typical batches finish in a single wave. ([#671](https://github.com/FujiwaraChoki/supoclip/pull/671))

## 2026-12-08

- **New:** On Creator, a video longer than your per-video limit can now be clipped all the way through. When you paste a long stream or VOD, choose "Clip all parts": SupoClip cuts it into parts of about an hour, starts them one after another, and links every part from each part's page. It uses the video's own length in minutes, with no minute counted twice where parts overlap. Rolling out gradually. ([#656](https://github.com/FujiwaraChoki/supoclip/pull/656))

## 2026-12-05

- **Improved:** SupoClip’s Terms of Service, Privacy Policy, site footer, and emails now show the operator’s new legal name, Yves Computer Company LLC. The legal pages also list the company’s address for legal notices. ([#649](https://github.com/FujiwaraChoki/supoclip/pull/649))

## 2026-12-04

- **Improved:** YouTube is now named by its word "YouTube" in rows, badges and the calendar, linked back to the video or channel, instead of a shrunken icon (YouTube's brand rules only allow its icon at full size). The YouTube account is now simply called "YouTube". ([#645](https://github.com/FujiwaraChoki/supoclip/pull/645))
- **Improved:** Disconnecting YouTube now deletes what SupoClip stored from YouTube for that channel: its name and picture, the links to your published Shorts, and their view, like and comment counts. Your posts stay in SupoClip with their titles and captions, and nothing on YouTube changes. The same happens when you remove SupoClip's access in your Google account. YouTube stats and channel details are refreshed regularly and deleted if they can't be refreshed within 30 days; Analytics and Settings → Social show when they were last updated. ([#646](https://github.com/FujiwaraChoki/supoclip/pull/646))
- **Improved:** Clip generation runs several times faster from start to finish. Clip checks now inspect candidate segments in parallel and stop early once enough clean clips are found, vertical framing and rendering fuse cutting, crossfades, reframing, sharpening, and subtitle burning into a single pass without intermediate re-encodes, lower-resolution exports scale natively instead of encoding twice, and workers automatically scale parallel clip rendering to the machine's CPU cores (with optional hardware video encoding via `FFMPEG_VIDEO_ENCODER`). ([#644](https://github.com/FujiwaraChoki/supoclip/pull/644))

## 2026-12-03

- **New:** Planned maintenance is announced ahead of time. From two days before a scheduled window, a banner on every page of the app says when SupoClip will be briefly unavailable (in Zurich time), and says so again while the maintenance is running. The status page lists upcoming and running maintenance too. ([#643](https://github.com/FujiwaraChoki/supoclip/pull/643))
- **Improved:** Clip generation starts and finishes faster on YouTube links, streams, and high-resolution uploads. Selected video sections now download only the clips you need (fetching backups only if a static slate is skipped), assemble slices in parallel, read on-screen text in parallel during vertical framing, and scale down 4K or high-frame-rate uploads while transcription is already running. ([#640](https://github.com/FujiwaraChoki/supoclip/pull/640))

## 2026-12-02

- **Fixed:** During the Black Friday sale, a Pro subscriber who upgrades to Creator now gets the sale discount on the plan change: Stripe's confirmation page prices the rest of the period on Creator at 40% off, with the unused Pro time credited in full, and, on monthly billing, the next three invoices are $14.99 instead of $24.99. The upgrade amount shown before you confirm includes the discount. After the sale, and for any other plan change, nothing is discounted; a subscription that already has the sale or a bigger discount keeps it. ([#636](https://github.com/FujiwaraChoki/supoclip/pull/636))

## 2026-12-01

- **Improved:** The landing page hero lists its notices one per line, centered on every screen size, and the duplicate "Now clipping live streams" pill is gone from the hero (the live clipping section stays). ([#632](https://github.com/FujiwaraChoki/supoclip/pull/632))
- **New:** Live clipping is open to everyone on Creator and Team. Paste a YouTube, Twitch or Kick stream while it's live and clip the newest 15 minutes to 2 hours, or keep clipping: a new batch every 30 minutes until the stream ends. Creator's plan features now list it, and the guides and FAQ no longer say live streams aren't supported. ([#631](https://github.com/FujiwaraChoki/supoclip/pull/631))
- **Fixed:** Clipping a YouTube stream that has been live for a very long time, such as a 24/7 news channel, no longer fails with "the stream may not let viewers rewind that far": the part is now cut from where the stream's recording really ends. Keep clipping also no longer stops after the first part on a stream that has been live for more than 12 hours: the 12-hour limit now counts from when you started clipping. A part that was created while a check was interrupted is picked up instead of failing the session, and pressing Stop while a check is running no longer lets one more part through. ([#631](https://github.com/FujiwaraChoki/supoclip/pull/631))
- **New:** The landing page shows live stream clipping: a "Now clipping live streams" pill in the hero and a new section with an animation of a stream being clipped while it is live, in every landing language. ([#630](https://github.com/FujiwaraChoki/supoclip/pull/630))
- **Improved:** The verification, password reset and API key emails now say they are automatic, show one clear button with a plain link, state how long the link is valid, and say where to get help, so people stop replying to them. ([#611](https://github.com/FujiwaraChoki/supoclip/pull/611))
## 2026-11-30

- **New:** Clip Studio now lets you save your edited video directly back to a clip with **Save clip** in the header (or by keeping **Save changes to clip** enabled on background exports, or clicking **Save to clip** on any finished export). Your saved edits immediately update the clip used for social publishing, downloads, and playback on the task page. ([#627](https://github.com/FujiwaraChoki/supoclip/pull/627))
- **Improved:** The publish drawer now warns you with a direct link back to Clip Studio when a clip has unsaved editor changes, so you don't accidentally publish the unedited version. ([#627](https://github.com/FujiwaraChoki/supoclip/pull/627))
- **Fixed:** Fixed Clip Studio draft saving, conflict, and export reliability issues—eliminating false "Recovered local draft" warnings, stuck browser storage alerts, conflict banners clearing on undo, rebuild/export race conditions, unrefunded credits on stalled AI edits, and export queue entries disappearing during transient polling errors. ([#627](https://github.com/FujiwaraChoki/supoclip/pull/627))
- **Fixed:** Fixed Clip Studio preview and rendering bugs—stopping FX audio on pause or seek, advancing the timecode during freeze frames and replaying trailing freezes cleanly, correcting double-scaled blur on FX frames, keeping active karaoke words legible when the pill matches the accent colour, improving inline caption editing on wrapped lines and animated templates, preventing filtergraph crashes when combining B-roll with behind-the-speaker text, and preserving audio on loop-crossfade-only exports. ([#627](https://github.com/FujiwaraChoki/supoclip/pull/627))
- **Fixed:** Fixed Clip Studio timeline, B-roll, inspector, and task-page bugs—preventing empty trim or word-timing inputs from breaking edits, keeping the playhead inside kept segments after deleting a segment, holding the end time steady when trimming B-roll's left edge, removing split FX cue siblings and preventing edited AI cues from reappearing, blocking overlapping speed-ramp drags, letting `Cmd/Ctrl+S` and `Cmd/Ctrl+Z` work from sliders and controls, fixing multi-clip combine with auto-fit layouts or style-only FX, and stopping clip navigation keys from firing while the publish sheet is open. ([#627](https://github.com/FujiwaraChoki/supoclip/pull/627))
- **Improved:** Rewrote the landing page copy across all supported languages to explain more clearly what SupoClip does, highlight the free first clip and zero-watermark exports, and spell out how hour-based pricing, direct YouTube Shorts and TikTok publishing, and Docker self-hosting work. ([#626](https://github.com/FujiwaraChoki/supoclip/pull/626))
- **Fixed:** Vertical clips keep moving gameplay large when chat appears in a corner, follow speakers through faster movements, and keep more desktop borders out of stacked views. ([#624](https://github.com/FujiwaraChoki/supoclip/pull/624))
- **Improved:** Paste a link to a long stream or VOD and SupoClip checks its length right away, before you press Generate. If it's over your plan's per-video limit you can pick a part to clip, or, when Creator takes the whole video, upgrade and see what the switch costs for the rest of your billing period. After checkout you're back on Home with your link still in the box, ready to clip all of it. ([#617](https://github.com/FujiwaraChoki/supoclip/pull/617))
- **Improved:** Paste a live stream link and SupoClip says so right away. On Creator the live options appear before you press Generate. On Pro you get an "Upgrade to Creator to clip … live" button with the price of the switch for the rest of your billing period, and after checkout you're back on Home with the stream link in the box and the live options unlocked. Where live clipping isn't available yet, a stream that is still live, hasn't started, or is still being processed says so and what to do instead of "we couldn't read this video's length", a Twitch or Kick channel link points you to the channel's past broadcasts, and a Twitch or Kick VOD of a stream that is still running is no longer accepted half-finished. ([#617](https://github.com/FujiwaraChoki/supoclip/pull/617))
- **Fixed:** A clip no longer ends on the first word or two of the next sentence. When long pauses are cut out, the sentence that just finished and the one after it sit in separate pieces of the clip, and a clip that reached its length limit or was made again after a settings change could keep a scrap of the next sentence ("…that I saw. The"). Such a clip now ends on the sentence that finished. A clip whose last sentence cannot be finished in time also stops running several more seconds into it and cutting off inside a word; it ends on a whole word. This covers the cases the sentence-based cut does not reach: clips made again from stored cuts, clips with a replayed hook, and videos whose transcript cannot be divided into sentences. ([#625](https://github.com/FujiwaraChoki/supoclip/pull/625))
- **Improved:** The transcript the AI reads when it picks moments is now divided where sentences end. A long stretch from one speaker used to be cut every 24 words, wherever the count ran out, which offered the AI clip edges in the middle of sentences. Moments are now picked on whole sentences to begin with, so fewer of them need their opening or ending moved afterwards. This reads the sentence marks of other scripts too, such as Hindi, Urdu, Arabic and Japanese. ([#625](https://github.com/FujiwaraChoki/supoclip/pull/625))
- **Improved:** Openings that continue the line before them ("But…", "And…") are now recognised in Romanian and Indonesian, so such a clip takes in the line it follows, and are weighed when clips are ranked in Spanish, Portuguese, French, Italian, Dutch, Romanian and Indonesian as they already were in English and German. A moment the AI picked too long is shortened to a line that ends a sentence instead of to whichever line came last. ([#625](https://github.com/FujiwaraChoki/supoclip/pull/625))
- **Fixed:** The library shows every generation, not just the newest 50. It loads 50 at a time with a **Load more** button at the bottom, and the header counts all of them. ([#622](https://github.com/FujiwaraChoki/supoclip/pull/622))
- **Fixed:** Videos no longer sit at "Creating clip" or "Downloading selected segments" for minutes while other clips are being made. Finding the clean start and end of each clip used to pause all of a render server's work, including picking up new videos and showing progress; it now runs alongside it. ([#621](https://github.com/FujiwaraChoki/supoclip/pull/621))
- **Improved:** Accounts can process three videos at once (up from two), and team workspaces four, so fewer videos wait in the queue. ([#593](https://github.com/FujiwaraChoki/supoclip/pull/593))
- **Fixed:** New clips start promptly even when a connection between our servers stops answering. Before, the worker could wait several minutes on one silent connection before it picked up the next video, so clips sat in the queue. It now gives up on that connection after 20 seconds, reconnects and carries on, and a video it was about to start is never lost or made twice. ([#592](https://github.com/FujiwaraChoki/supoclip/pull/592))
- **Fixed:** Extra rendering capacity now comes online during busy periods even while our main render server is briefly unresponsive, instead of being turned away and paused for half an hour, so clips wait less in the queue. ([#596](https://github.com/FujiwaraChoki/supoclip/pull/596))
- **Fixed:** The Black Friday sale runs until the end of Sunday, December 6, as announced. It had ended early on November 30; 40% off Pro and Creator applies again automatically at checkout. ([#619](https://github.com/FujiwaraChoki/supoclip/pull/619))

## 2026-11-29

- **Fixed:** Clip boundary review follows the configured clip-ranking model by default. ([#604](https://github.com/FujiwaraChoki/supoclip/pull/604))

## 2026-11-28

- **New:** Creator can clip YouTube, Twitch and Kick streams while they're still live: paste the channel or live link, clip the newest 15 minutes to 2 hours, or keep clipping until the stream ends with a new batch of clips every 30 minutes. Each batch uses only its new minutes and can be stopped from the project. Rolling out gradually. ([#606](https://github.com/FujiwaraChoki/supoclip/pull/606))
- **Improved:** The Black Friday sale covers both billing periods: 40% off the first year on yearly Pro and Creator, and 40% off the first 3 months on monthly. Pricing opens on yearly while the sale runs. ([#602](https://github.com/FujiwaraChoki/supoclip/pull/602), [#603](https://github.com/FujiwaraChoki/supoclip/pull/603))
- **Improved:** Clip generation renders roughly 3× faster end-to-end with the same visual quality. Rendering now bounds encoder threads to prevent CPU contention, avoids redundant re-encoding on 720p plans, runs caption detection and layout checks in parallel, and renders multiple clips of a video at the same time. ([#597](https://github.com/FujiwaraChoki/supoclip/pull/597))

## 2026-11-27

- **New:** Black Friday sale: 40% off Pro and Creator until Sunday, December 6. Monthly plans are 40% off for the first 3 months and yearly plans for the first year. The discount is applied automatically at checkout, and the landing page shows the sale prices and a Black Friday animation. ([#594](https://github.com/FujiwaraChoki/supoclip/pull/594))

## 2026-11-26

- **Fixed:** TikTok posts scheduled or published through the agent now default to public visibility once TikTok publishing is audited (falling back to private automatically if your TikTok account is set to private), and post cards show the chosen visibility. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Fixed:** Asking the agent to fill your posting calendar now confirms your platforms, posting cadence, and lineup before scheduling multiple posts unless you already specified them, and restarting a video in a different layout no longer collides with an in-progress job. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Improved:** Short clips under a minute with spoken dialogue now get a real hook title and virality score instead of falling back to an untitled zero-score starter clip. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Fixed:** Removing burned-in source captions no longer blurs across a streamer or reactor's facecam in gaming and reaction layouts. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Fixed:** Two-person side-by-side video calls and streams now stay stacked cleanly top and bottom—even when one speaker is masked or partially obscured—without falling back to a small letterboxed strip, flipping mid-clip, or leaving large black bars inside split panels. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Fixed:** Loud screams and sudden peaks in rendered clips no longer clip above 0 dBFS after AAC encoding. ([#588](https://github.com/FujiwaraChoki/supoclip/pull/588))
- **Fixed:** A short network hiccup between our servers no longer stops new clips and scheduled posts from starting. Before, it could hold up clip generation and publishing for several minutes and interrupt clips already rendering. ([#587](https://github.com/FujiwaraChoki/supoclip/pull/587))

## 2026-11-25

- **Fixed:** Home opens the standard clip creation form if it cannot load Agent or onboarding status, so you can keep working. ([#585](https://github.com/FujiwaraChoki/supoclip/pull/585))
- **New:** A new guide on the blog covers how to make money clipping podcasts and streams—including how Whop Content Rewards CPM campaigns, fees, and per-clip caps work, platform originality rules on TikTok and YouTube Shorts, an interactive income calculator, and how to move into client retainers. ([#584](https://github.com/FujiwaraChoki/supoclip/pull/584))
- **Improved:** On the pricing page, the Team plan is now one wide card under Self-Hosted, Pro and Creator, with its price and seats on one side and what it includes on the other, so the individual plans have more room. The space between each plan's description and its price is tighter, and the Pro and Creator upgrade buttons have a soft animated edge. ([#583](https://github.com/FujiwaraChoki/supoclip/pull/583))
- **Fixed:** Vertical clips fill the screen. A clip used to fall back to a small 16:9 picture between blurred bars whenever a shot had no close-up face, showed people far apart, or had a line of text near the edge, and one such shot could shrink the whole clip. Talking heads, interviews, vlogs and gameplay now always get a full-height crop on the person or the action. The full-width picture is kept only for shots that really are text: slides, a document, a quiz card. A vertical video that was re-published inside a wide frame is cropped to the vertical picture itself, without a strip of its side bars. ([#581](https://github.com/FujiwaraChoki/supoclip/pull/581))
- **Fixed:** Clips open on the first word of a sentence and close on the last word of one, in every language. The opening and ending are now placed on whole sentences instead of on the nearest second, so a clip no longer starts in the middle of a clause, drops the first word of a question, or stops before a sentence is finished. A clip that opens on "But…" or "So…" takes in the line it follows when the same person said it just before; a bare "Yeah, exactly." at the start is skipped; a short answer comes with its question, and a question at the end keeps its answer. Where people talk without a breath, the cut now lands on the quietest instant between two words, a clip no longer ends on the first word of somebody's reply, and a sentence the speaker drops and starts again is not used as an opening or an ending. ([#581](https://github.com/FujiwaraChoki/supoclip/pull/581))
- **Improved:** After the moments are picked, each clip's first and last sentence are checked once more against what the clip is about: a clip that opens on "he" or "that" with nobody named starts on the sentence that names them, a clip that opens on the last lines of the topic before starts where its own subject does, and a clip that stops just before the answer or the punchline keeps it. ([#581](https://github.com/FujiwaraChoki/supoclip/pull/581))
- **Improved:** The audio around every cut is now listened to once more. Where the transcript timed a word a little late or put a full stop one phrase too far, the cut follows what is actually said, so a clip does not end on the first word of somebody's reply or halfway into the next sentence. ([#581](https://github.com/FujiwaraChoki/supoclip/pull/581))
- **Fixed:** Videos that already have subtitles burned in no longer get a second caption layer on top of them. When the source's own captions already show what is said and stay whole in the vertical frame (a Short, a repost, a portrait video inside a wide one), SupoClip leaves its captions off. When the 9:16 crop cuts the source's subtitles off at the sides, they are painted out and replaced by one clean caption layer; this includes a game's own subtitles in gameplay clips and big creator captions at the top or the bottom of the picture. Small plain subtitles and heavy display fonts, which were not recognised before, are now read as text, and so is a subtitle that is on screen for only a second. ([#581](https://github.com/FujiwaraChoki/supoclip/pull/581))
- **Improved:** Every new account is now guided by Agent and gets its first clip free, from its own video, before choosing a plan. This used to be shown to half of new accounts while we compared it with the old onboarding. ([#579](https://github.com/FujiwaraChoki/supoclip/pull/579))
- **Fixed:** After you pick a plan from your free preview, the rest of its clips are now always made, even if you closed the page before your payment went through. ([#580](https://github.com/FujiwaraChoki/supoclip/pull/580))

## 2026-11-24

- **New:** On the Creator plan, your home screen can be an agent. Tell it what you want in your own words ("clip this and post the best three this week", "cut the ums from clip 2", "how are my clips doing?") and it does the work: starts projects, edits clips in the studio, writes captions, finds good times and schedules or publishes posts. It shows choices to tap when there's a decision to make, picks up a project when it finishes, remembers your preferences, and always asks before posting anything right away. You choose agent or the create form once, can switch in Settings, and a link under either one opens the other just this time. On Pro you can try the agent with a few free messages. ([#573](https://github.com/FujiwaraChoki/supoclip/pull/573))
- **New:** New accounts can be guided by Agent: it asks what you make, shows a few clips made from real podcasts, and walks you to your first clip on the real pages, pointing at what to tap. Your first clip from your own video is free. Agent finds every strong moment in it, makes the best one, and the rest are made right in the same project when you pick a plan. The first time you open a page, Agent pops up to say what it's for. ([#573](https://github.com/FujiwaraChoki/supoclip/pull/573))
- **New:** A posting calendar shows everything you've scheduled, posted or that failed, by month or week. Drag a post to another day to move it, open it to change the time or caption, filter by platform, or ask the agent to fill the gaps. ([#573](https://github.com/FujiwaraChoki/supoclip/pull/573))
- **New:** Creators in the creator program who live in the US, the UK, Canada, Switzerland or Europe now earn 30% of what the people who subscribe with their code pay, for their first 12 months, on top of free Pro. Creators elsewhere keep free Pro and their code. Creators set up payouts once through Stripe from their creator page and are paid to their bank every month; the page shows what's pending, ready and paid. Refunded or charged-back payments don't count. ([#572](https://github.com/FujiwaraChoki/supoclip/pull/572))
- **Fixed:** With dynamic edits, the big stacked words that open a clip no longer cover the speaker's face. They move below the chin (or above the head) when the face is where they would go, and the clip no longer zooms in underneath them. A clip whose big opening words never appear keeps its hook title. ([#571](https://github.com/FujiwaraChoki/supoclip/pull/571))
- **New:** Two new comparison articles on the blog: SupoClip vs OpusClip vs Klap vs Vizard (free plans, price per hour of video or per clip, exports, publishing and APIs) and the best free OpusClip alternatives, covering what hosted free tiers really include and open-source clippers with no watermark. Every claim about another product links to that company's own page. ([998d5da](https://github.com/FujiwaraChoki/supoclip/commit/998d5da20eb38846068763c9b08ea146a016c1dc))

## 2026-11-23

- **Improved:** In Brazil you can now pay for Pro or Creator with Pix, monthly or yearly. You approve the subscription once in your bank app and renewals are charged from there, with your bank's usual notice a few days before. ([#569](https://github.com/FujiwaraChoki/supoclip/pull/569))
- **Improved:** Pro and Creator can upload much larger files: up to 60 GB on Pro, 90 GB on Creator and Team (it was 4 GB on every plan). A full-length recording, even in 4K, now fits, so the plan's video length is the only limit you meet. Videos above 1080p are still scaled down before clipping. ([#567](https://github.com/FujiwaraChoki/supoclip/pull/567))
- **New:** Soniox is now available as a transcription provider alongside AssemblyAI, local Whisper, and YouTube captions. Set `TRANSCRIPTION_PROVIDER=soniox` and `SONIOX_API_KEY` to transcribe with word-level caption timing, speaker diarization, and automatic language detection at lower cost. ([#568](https://github.com/FujiwaraChoki/supoclip/pull/568))
- **New:** If an upgrade doesn't go through, for example because a card was declined, you now get one email with a link that takes you straight back to the payment page to try another card or payment method. The link works for 30 days, and you get at most one of these a month. Turning off product emails turns these off too. ([#566](https://github.com/FujiwaraChoki/supoclip/pull/566))
- **Improved:** New accounts now confirm their email address before they start. After signing up you get a link by email; open it and you're signed in and taken where you were headed. Signing in before then sends a fresh link. Existing accounts are not affected. ([#526](https://github.com/FujiwaraChoki/supoclip/pull/526))
- **Improved:** Pages you have already opened, like the library, a task or settings, now show up instantly when you go back to them and refresh in the background. Lists also refresh when you return to the tab, and no longer flash while they reload after you change something. ([#563](https://github.com/FujiwaraChoki/supoclip/pull/563))
- **Improved:** The payment page you see when upgrading now carries SupoClip's name, logo and colours. ([#562](https://github.com/FujiwaraChoki/supoclip/pull/562))

## 2026-11-22

- **Fixed:** In a split screen of two people, captions now sit on the line between the two halves instead of across the lower person's mouth or chin. ([#561](https://github.com/FujiwaraChoki/supoclip/pull/561))
- **Fixed:** In a handheld scene where the camera swings between several people, the clip no longer follows the wrong spot and shows a wall. A stretch like that now keeps the whole picture. ([#560](https://github.com/FujiwaraChoki/supoclip/pull/560))
- **Fixed:** A video that cuts from a calm scene into busy handheld footage is now framed scene by scene. The cut used to go unnoticed, the two scenes were treated as one shot, and the clip could come out as a small picture between blurred bars. ([#559](https://github.com/FujiwaraChoki/supoclip/pull/559))
- **Fixed:** In gameplay clips the title at the start no longer covers the game's own labels. An hour label, timer or money counter that sits where the title is shown now appears once the title has gone, instead of the two being printed on top of each other. ([#558](https://github.com/FujiwaraChoki/supoclip/pull/558))
- **Improved:** The upgrade dialog now shows a moving two-column gallery of live-playing vertical clips made with SupoClip beneath the plan's monthly hours, along with a link to the full examples catalog. ([#557](https://github.com/FujiwaraChoki/supoclip/pull/557))
- **Improved:** SupoClip's top five creator guides on the blog—covering GTA 6 clipping (including its interactive payout calculator and moment map), Twitch VODs, video podcasts, finding the best moments, and word-by-word captions—are now localized in Spanish, Portuguese, and Bahasa Indonesia. ([#556](https://github.com/FujiwaraChoki/supoclip/pull/556))

## 2026-11-21

- **Fixed:** Gameplay videos where two or three creators sit side by side over the game (no camera frame around them) are now laid out as gameplay: the creators on top, the game filling the rest. They used to come out as a small picture between blurred bars, or as two faces with no game in view. ([#550](https://github.com/FujiwaraChoki/supoclip/pull/550))
- **Fixed:** The title at the start of a clip no longer lies across a face when the clip opens on one person and cuts to a split screen a moment later. It sits between the two halves only when the split screen fills most of the time the title is shown, and at the top otherwise. ([#548](https://github.com/FujiwaraChoki/supoclip/pull/548))
- **Fixed:** Videos with black bars baked in (a film look inside a normal 16:9 file) are framed on the picture, not on the bars. The clip no longer shows black bands at the top and bottom of a full-height crop, a stripe between split-screen panels or dark bands in the blurred background, and the picture is larger. A subtitle or channel logo that sits inside a bar goes with it. Applies to clips in the Auto format. ([#546](https://github.com/FujiwaraChoki/supoclip/pull/546))
- **Fixed:** In a conversation filmed over the shoulder, the person seen from behind no longer gets half of a split screen. When one of two people faces the camera and the other has their back to it, the clip shows the one facing the camera; two people filmed from the side keep their two panels. A split screen also no longer flickers to another framing for a fraction of a second in the middle of a shot. ([#545](https://github.com/FujiwaraChoki/supoclip/pull/545))
- **Fixed:** Captions follow the way people speak. A caption line now ends where a sentence ends, so one line no longer carries the end of one sentence and the start of the next, and it leaves the screen with its last word instead of staying frozen through a pause (a laugh, a silent stretch of gameplay) with the next words already readable. A sentence of five or six words is shared evenly over two lines instead of leaving a single word behind. A line too brief to read in fast speech joins its neighbour. Applies to newly made clips and re-renders. ([#534](https://github.com/FujiwaraChoki/supoclip/pull/534))
- **Fixed:** Clips made from a video that was analysed before keep their virality score and hook type. They used to show no score at all, and the saved analysis lost its scores for everyone who clipped that video afterwards. Saved analyses that already lost their scores are analysed again. Clips that were already made without a score keep it. ([#534](https://github.com/FujiwaraChoki/supoclip/pull/534))
- **Fixed:** A clip no longer opens on a few frames of the previous scene or closes on a few frames of the next one. When the source cuts within a moment of the clip's first or last frame, those frames are replaced by a held frame of the clip's own shot; the sound and the length do not change. The same goes for black frames and a short fade to or from black at a clip's edge. ([#534](https://github.com/FujiwaraChoki/supoclip/pull/534))
- **Fixed:** Two clips of one video no longer show mostly the same footage. A pick that shares more than a third of a stronger pick, or that is mostly covered by stronger picks together, is left out and the next-best moment takes its place. ([#534](https://github.com/FujiwaraChoki/supoclip/pull/534))
- **Improved:** The site footer now shows SupoClip's full operating company imprint, including its registered address and contact phone number. ([#547](https://github.com/FujiwaraChoki/supoclip/pull/547))
- **Fixed:** Clips from very long YouTube videos (six hours and up, including day-long streams) no longer fail on every try. SupoClip now downloads just the parts it needs from them instead of falling back to the whole video, and a video too large to download in full now fails right away with a clear message instead of after a long wait. ([#544](https://github.com/FujiwaraChoki/supoclip/pull/544))
- **Improved:** The pricing modal shows the full Self-hosted card again, with what self-hosting includes and a direct link to the self-hosting guide alongside the hosted plans. ([#532](https://github.com/FujiwaraChoki/supoclip/pull/532))
- **Improved:** Self-hosted installs are no longer capped by the hosted video length limit. YouTube, Twitch, Kick, and uploaded videos are no longer rejected at 90 minutes (upload size, download size, and processing time limits still apply), and the create screen no longer shows a video-length limit on self-hosted setups. ([#525](https://github.com/FujiwaraChoki/supoclip/pull/525))
- **New:** An Examples page at /examples shows real clips SupoClip made from public videos (podcasts and interviews, gaming streams and vlogs), with each clip's hook title, length, virality score and caption style. Hover a clip to preview it, click or tap to play it with sound, filter by category, and follow the credit to the creator's original video. ([#527](https://github.com/FujiwaraChoki/supoclip/pull/527))
- **Improved:** Pricing shows each plan's two limits side by side: video per month and the longest single video. When a video is over Pro's limit, the prompt offers "Upgrade to Creator (up to 180 min per video)" straight to checkout next to the part picker, and a livestream that is still going, or a video whose length can't be read, gets a plain explanation instead of an error. ([#522](https://github.com/FujiwaraChoki/supoclip/pull/522))
- **New:** Clip part of a long video. When a YouTube video, Twitch or Kick VOD, or upload is longer than your plan's per-video limit, pick the part you want (up to your plan's limit) and SupoClip clips just that part. Only the part is downloaded and processed, only its minutes count toward your month, and clip times still show where each moment sits in the full video. ([#521](https://github.com/FujiwaraChoki/supoclip/pull/521))
- **Improved:** Pro now takes videos up to 2 hours long (was 90 minutes), from YouTube, Twitch, Kick or an upload. Creator stays at 3 hours per video, and monthly minutes are unchanged. ([#520](https://github.com/FujiwaraChoki/supoclip/pull/520))
- **Fixed:** Uploads you left unfinished, for example by closing the tab on your phone mid-upload, no longer block new uploads with "Upload limit reached". Closing the page now cancels the upload, and an upload that has sent nothing for three hours no longer counts against your limit. Slow uploads that keep making progress are never cut off. ([#524](https://github.com/FujiwaraChoki/supoclip/pull/524))
- **New:** Team workspaces and a Team plan with seat-based pricing. Create a shared workspace to pool monthly video hours (60 hours and 3 seats included, plus 15 extra hours for each additional seat) and AI edits across your editors, invite teammates by email with Owner, Admin, and Member roles, set optional per-member monthly video and AI edit limits, switch workspaces from the sidebar once you belong to a team, and adjust seats directly from Settings → Team & workspaces. ([#500](https://github.com/FujiwaraChoki/supoclip/pull/500))
- **Improved:** The bottom of the sidebar is now a single account row: your name, the minutes you have left this month with a ring that fills as you use them, and What's new right beside it. Click it for the theme, team actions and sign out, and hover Usage to see this month's limit in every workspace you belong to, including your own limit inside a team. ([#500](https://github.com/FujiwaraChoki/supoclip/pull/500))
- **New:** Dynamic edits. Pick an edit intensity and your clips are edited the way short-form editors do it: Subtle adds outlined subtitles and a quiet music bed, Bold adds Hormozi-style captions on a dark pill, word by word with the key word boxed, and punch-ins that hold, and Max adds heavy outlined caps, a reframe on almost every line, louder hits and the odd flash at a cut. Sound effects land only on cuts and on-screen moments, the music comes from 53 free-to-use tracks in seven moods (the AI picks one, or you do), and swear words are bleeped and shown as f*** in the captions. The clip's title is drawn to match the caption style you picked (a white label that hugs each line for the clean styles, big outlined type in the style's own colours for the loud ones), with the number or key word marked, sized to its length, at the top of the clip or just under a head it would otherwise cover. Three animated caption styles come with it (Highlighter, Emoji Drop and Behind Head); change the intensity of clips you already have on the results page, or fine-tune single effects in the clip studio. ([#479](https://github.com/FujiwaraChoki/supoclip/pull/479))
- **Fixed:** Clip titles keep the sign that belongs to a number (90%, $40) and all titles of one video use the same capitalisation. ([#479](https://github.com/FujiwaraChoki/supoclip/pull/479))
- **Improved:** The homepage has a Dynamic edits section: play one clip at Off, Subtle, Bold and Max and switch between them while it plays. ([#479](https://github.com/FujiwaraChoki/supoclip/pull/479))
- **Fixed:** Gaming clips from streams where the camera sits in a circle now get the camera on top and the game below. Before, a calm scene could be cropped onto the streamer's face, hiding the game. ([#501](https://github.com/FujiwaraChoki/supoclip/pull/501))
- **Fixed:** In gaming clips where the game's own subtitles are left without captions, one or two leftover words no longer stay frozen on screen for many seconds, and stray scraps of a subtitled line are no longer captioned on their own. ([#499](https://github.com/FujiwaraChoki/supoclip/pull/499))

## 2026-11-20

- **Improved:** Captions no longer repeat what a game already writes on screen. When a game shows its own subtitles for a character's line, SupoClip leaves its captions off for that voice, and a stray sound heard as a word in a video without speech gets no caption either. What you say yourself is captioned as before. ([#493](https://github.com/FujiwaraChoki/supoclip/pull/493))
- **Fixed:** Gaming clips no longer show a channel logo or a drawn avatar as if it were your camera. The logo is cut out and set as a small sticker at the top of the clip, out of the way of the game. When the game stands still beside your camera, such as on the character's phone, the part of the picture that matters fills the space under your camera, without your camera in it a second time and without blurred bars. A streamer shown without a camera frame is no longer repeated in the game picture below, and the frame goes back to the game when they leave the screen. ([#493](https://github.com/FujiwaraChoki/supoclip/pull/493))
- **Fixed:** Edited videos keep their on-screen text: a caption, title card or map label that a full-height crop would cut through now keeps the whole picture, and a drawn map is no longer cropped as if it were gameplay. ([#493](https://github.com/FujiwaraChoki/supoclip/pull/493))
- **Fixed:** A video with almost no speech, such as gameplay with music and no commentary, could come back as a clip under a second long. Cutting long pauses now checks the silence before the first word and after the last one for action, the way it already did between words, and a selected moment is never trimmed to less than three seconds. When such a video is built from chapters with title cards, like a comparison, the clip is now the first whole chapter instead of the first 30 seconds, which used to stop halfway through it. ([#492](https://github.com/FujiwaraChoki/supoclip/pull/492))
- **Fixed:** A gameplay stream keeps the camera-on-top layout through cutscenes and conversations where a game character's face is larger than yours, and footage of a person filmed in real life is no longer framed as gameplay. ([#497](https://github.com/FujiwaraChoki/supoclip/pull/497))
- **New:** Turn on publish emails under Settings → Notifications to get an email as soon as a clip finishes publishing to a connected social account, with a direct link to the live post. ([#496](https://github.com/FujiwaraChoki/supoclip/pull/496))
- **Fixed:** TikTok publishing is back: connect a TikTok account and publish or schedule clips directly as public or private posts again. If an account hits TikTok's daily posting limit, SupoClip now explains the limit clearly instead of retrying automatically. ([#494](https://github.com/FujiwaraChoki/supoclip/pull/494))
- **Fixed:** When no strong moment is found and SupoClip makes a starter clip instead, videos whose length isn't a whole number of seconds can now be opened in the clip studio. ([#422](https://github.com/FujiwaraChoki/supoclip/pull/422))
- **Fixed:** Starter clips made before that fix, and starter clips built from an earlier analysis of the same video, also open in the clip studio now instead of asking you to retry in a minute. ([#422](https://github.com/FujiwaraChoki/supoclip/pull/422))
- **Fixed:** Creating an account failed on fresh self-hosted installs with a generic "Failed to create account" because the database setup lagged the app by a few columns and tables. New installs now create the full schema, existing installs can catch up with one command (see the troubleshooting guide), and SupoClip warns at startup when its database is out of date. Sign-in and sign-up also say when the server, not the form, is the problem. ([#481](https://github.com/FujiwaraChoki/supoclip/pull/481))
- **Fixed:** Self-hosted installs no longer show YouTube imports as degraded from the start. The status page and the library banner begin as operational and only warn when an operator posts an incident. ([#481](https://github.com/FujiwaraChoki/supoclip/pull/481))
- **Improved:** Gaming clips handle more streams: compilations give every streamer their own camera panel instead of a crop that cut the cameras off, a camera that changes size mid-clip is followed, streamers shown without a camera frame get a head-and-shoulders panel, and the camera is found in clips where a game cutscene used to hide it. Reaction videos with a small logo are no longer framed as gameplay. ([#482](https://github.com/FujiwaraChoki/supoclip/pull/482))
- **Improved:** Side-by-side comparison videos (two games next to each other) stack the two pictures instead of cropping through the divider, a stream keeps the camera-on-top layout when the game stands still, such as on the map, in a menu or on the character's phone, and cameras with a faint or decorated border are found more often. ([#483](https://github.com/FujiwaraChoki/supoclip/pull/483))

## 2026-11-19

- **Improved:** Gameplay streams are framed for vertical video: your camera sits on top and the game fills the rest, with the minimap kept, instead of a crop around your camera that cut the game off. Works for single-streamer videos with a camera on screen, including story games without a HUD. ([#471](https://github.com/FujiwaraChoki/supoclip/pull/471))
- **New:** Change the email address you sign in with from Settings → Account. You confirm with a code sent to your current address, then a code sent to the new one. Your receipts move to the new address too, your other devices are signed out, and the old address gets a notice. ([#464](https://github.com/FujiwaraChoki/supoclip/pull/464))
- **Improved:** Individual creators can now self-host SupoClip and monetize their clips without asking: post to your own YouTube, TikTok, Reels and Shorts channels, earn from them, and join clipping campaigns that let you clip the content. Companies, agencies, freelance client work, team use and paid hosting still need written permission. The README has a short license FAQ, and the website's license wording is updated. Hosted plans are unchanged. ([#467](https://github.com/FujiwaraChoki/supoclip/pull/467))
- **Fixed:** A fully refunded subscription is now recorded as "Refunded" in cancellation reports instead of looking like a billing-risk (fraud or dispute) cancellation. The subscription still ends on a full refund; only disputes and fraud warnings are reported as billing risk. ([#466](https://github.com/FujiwaraChoki/supoclip/pull/466))
- **Fixed:** Some large uploads failed with a generic gateway error when you started a generation from them. Long recordings saved as fragmented MP4 (an option in recorders such as OBS) are now measured in about a second instead of reading most of the file. If a file still takes too long to read, SupoClip now says so and suggests re-exporting it with fast start ("optimize for web") or uploading a shorter or smaller file. No minutes are used. ([#463](https://github.com/FujiwaraChoki/supoclip/pull/463))
- **Fixed:** On some Safari versions, finishing checkout could show an error page on Settings instead of the thank-you note. The thank-you now appears with a simple fade when the browser cannot draw the wave. ([#462](https://github.com/FujiwaraChoki/supoclip/pull/462))
- **Fixed:** Pages no longer crash for people whose browser translates the site automatically, and Try again on the error page now reloads the page instead of leaving it stuck. ([#460](https://github.com/FujiwaraChoki/supoclip/pull/460))
- **Fixed:** A video no longer fails when file storage briefly rate-limits a download. SupoClip waits a moment and tries again before giving up. ([#461](https://github.com/FujiwaraChoki/supoclip/pull/461))
- **Under the hood:** Hosted SupoClip can add extra video workers when the queue backs up and remove them once they are idle, without stopping any video that is being made. It is off until switched on. ([#455](https://github.com/FujiwaraChoki/supoclip/pull/455))

## 2026-11-18

- **Fixed:** A clip generation no longer stalls for hours when its render server is briefly too busy to reach the job queue. The server waits longer and retries the connection instead of stopping, so queued generations keep moving. ([#449](https://github.com/FujiwaraChoki/supoclip/pull/449))
- **Fixed:** Background workers keep running when the job queue restarts or drops a connection. They reconnect and retry instead of stopping, and a connection that goes silent is given up after 30 seconds instead of leaving a worker idle for many minutes, so generations, scheduled posts and studio AI edits carry on. ([#449](https://github.com/FujiwaraChoki/supoclip/pull/449))
- **New:** After you subscribe or change plans, your plan card on Settings turns into a thank-you note with a colourful wave, and back into your upgraded plan when you click Done. ([#440](https://github.com/FujiwaraChoki/supoclip/pull/440))
- **Fixed:** The MCP tool for waiting on a generation returns by the requested timeout, even when the next status check is delayed or the API stalls. ([#442](https://github.com/FujiwaraChoki/supoclip/pull/442))
- **Improved:** SupoClip's new source license allows noncommercial self-hosting and forks. Internal business use, paid hosting, and other commercial use require written permission. The website footer links to the license, and Settings → About links to the original project and website. ([#441](https://github.com/FujiwaraChoki/supoclip/pull/441))
- **New:** Join the SupoClip Discord community from the homepage, changelog, or site footer to share clips, get editing tips, and vote on feature ideas. ([#437](https://github.com/FujiwaraChoki/supoclip/pull/437))
- **Under the hood:** Every feedback message, bug report, sales question and cancellation reason now also reaches the team's assistant chat, alongside Discord, with the same retries. Admins see it in the webhook list and can switch it off or test it. ([#435](https://github.com/FujiwaraChoki/supoclip/pull/435))
- **Fixed:** Feedback delivery no longer ties up the app during slow webhooks, retries stop reliably, and deleting an account clears saved feedback email addresses atomically. ([#433](https://github.com/FujiwaraChoki/supoclip/pull/433))

## 2026-11-17

- **Improved:** Clips with b-roll, handheld or POV footage, or a drone shot now fill the vertical frame with a crop on the action instead of showing the picture as a thin strip on a blurred background. Screenshots, documents, side-by-side comparisons and group shots still show the full picture, so nothing important is cut off. A single graph or slide cut into a talking-head clip is shown in full without shrinking the speaker for the rest of the clip. ([#432](https://github.com/FujiwaraChoki/supoclip/pull/432))
- **Fixed:** A stacked clip no longer shows the same person in both halves. In a handheld shot the layout now changes between stacked and a single crop the moment someone leaves the picture or the camera closes in on one person, and the crop stays on a person through a fast camera move. ([#470](https://github.com/FujiwaraChoki/supoclip/pull/470))
- **Under the hood:** Feedback, bug reports, sales questions and cancellation reasons sent from the app are now kept and followed up from one inbox, so none get lost when a chat channel is down. ([#433](https://github.com/FujiwaraChoki/supoclip/pull/433))

- **New:** A guide to clipping GTA 6 on the blog: what clipping campaigns pay, which clips get taken down, and the steps from a stream recording to finished vertical clips. It includes a payout calculator you can adjust to your own numbers. ([#431](https://github.com/FujiwaraChoki/supoclip/pull/431))
- **New:** New accounts get a welcome tour on their first visit. It opens with a short animation, shows how to make a first clip, then goes to each page in turn: Library, Social and Analytics, Agents & API and Settings, and ends back on Create at the link field. It can be skipped at any step. ([#423](https://github.com/FujiwaraChoki/supoclip/pull/423))
- **Improved:** Free accounts see what a plan gets them above the link field, with a short animation of a long video being cut into clips. The plan picker's self-hosting option is now a small link. ([#423](https://github.com/FujiwaraChoki/supoclip/pull/423))
- **Fixed:** Uploads and other requests are less likely to fail because the database ran out of connections. A server that has gone quiet, such as the previous release while it drains, now gives its unused database connections back after 10 minutes instead of holding them indefinitely. ([#428](https://github.com/FujiwaraChoki/supoclip/pull/428))
- **Fixed:** The clip studio no longer fails to open, or to start an export, when several clips load at the same moment. A request now uses one database connection at a time, the export list stops piling up refreshes behind a slow one, checking an export's file in storage no longer holds a connection, and a briefly busy server says to try again in a few seconds instead of showing a generic error. ([#429](https://github.com/FujiwaraChoki/supoclip/pull/429))
- **Fixed:** Creating a generation no longer fails when old deployments fill the database connection limit. Connection pools are bounded, and deployments require the previous release to be retired before another is staged. ([#427](https://github.com/FujiwaraChoki/supoclip/pull/427))

- **Fixed:** House promo codes in referral links or entered before checkout are recognised again when billing uses multiple payment accounts. Code validation now uses the same payment account as checkout. ([#382](https://github.com/FujiwaraChoki/supoclip/pull/382))
- **Fixed:** Long YouTube downloads save completed sections so a connection failure has less video to download again. Series jobs show a range for the wait, and the task page tells you when a download is taking longer than expected. ([#426](https://github.com/FujiwaraChoki/supoclip/pull/426))

## 2026-11-16

- **Fixed:** Exporting a clip while its clips are being regenerated no longer hangs and then fails. You're asked to try again in a moment, and if the clip was replaced you're told it's gone. ([#419](https://github.com/FujiwaraChoki/supoclip/pull/419))
- **Improved:** Accounts can process two videos at once, reducing waits when several videos are queued. ([#418](https://github.com/FujiwaraChoki/supoclip/pull/418))

- **Under the hood:** Hosted deployments can switch new requests to a ready frontend and API while uploads and downloads on the previous release finish. ([#412](https://github.com/FujiwaraChoki/supoclip/pull/412))

## 2026-11-15

- **Fixed:** Changing a project's settings no longer adds the next sentence to the end of a clip that stopped right before it. ([#401](https://github.com/FujiwaraChoki/supoclip/pull/401))
- **Fixed:** Every clip's sound now fades out over its last fraction of a second, so the end never clicks. The same goes for trimmed and split clips and for studio exports. ([#401](https://github.com/FujiwaraChoki/supoclip/pull/401))
- **Improved:** A host or presenter talking to the camera on their own is framed as a tight crop on their face and shoulders, with the eyes near the top third, instead of the whole picture shrunk into a band with a blurred fill below. Their hand gestures no longer make the clip fall back to the full frame. Only a face too small or too low to crop sharply still gets the full picture. ([#402](https://github.com/FujiwaraChoki/supoclip/pull/402))
- **Fixed:** Long videos processed with Claude Haiku have more room for their outlines, reducing incomplete outlines in series, topic, recap and trailer runs. ([#396](https://github.com/FujiwaraChoki/supoclip/pull/396))

- **New:** Settings → Agents & API shows how to connect Claude, ChatGPT or Grok: open the assistant's connector page, paste the SupoClip server URL and sign in. No key to copy. Each assistant lists which of its plans support this. Claude Code can sign in the same way. API keys moved into one tidy list with a Create key button; a new key opens with its Cursor and local config filled in. ([#403](https://github.com/FujiwaraChoki/supoclip/pull/403))

## 2026-11-14

- **Improved:** Interview clips are framed shot by shot instead of shrinking the whole video into a strip. When both people are on camera, each gets their own half of the screen, stacked; a close-up of one person becomes a tight crop on their face; on-screen graphics and b-roll are shown in full. The layout changes exactly on the video's own cuts. ([#392](https://github.com/FujiwaraChoki/supoclip/pull/392))
- **Fixed:** Long Twitch and Kick videos download the parts your clips use, instead of the whole stream, and a download that is still receiving data is no longer cut off after a few minutes. ([#394](https://github.com/FujiwaraChoki/supoclip/pull/394))
- **Fixed:** A subscriber-only or private VOD, and a VOD that is blocked in our regions, is reported as such instead of a generic "try again later". ([#394](https://github.com/FujiwaraChoki/supoclip/pull/394))
- **Fixed:** Age-restricted YouTube videos are now turned down when you submit them, with a note to download the video and upload the file instead. Before, they failed after a long wait with a message to retry, which couldn't work. No minutes are used. ([#391](https://github.com/FujiwaraChoki/supoclip/pull/391))

## 2026-11-12

- **Fixed:** Opening several clips in the studio at once no longer leaves one of them shorter than the clip. If the whole source can't be fetched, the studio says so instead of opening part of it. A clip that already opened short shows the problem and offers to rebuild its editing copy; your earlier draft stays downloadable. ([#379](https://github.com/FujiwaraChoki/supoclip/pull/379))
- **Fixed:** The studio opens a clip with the framing it was generated with, including face tracking and the blurred full-frame fit, instead of a centred crop. ([#379](https://github.com/FujiwaraChoki/supoclip/pull/379))
- **Fixed:** The studio no longer fills your browser's storage. It keeps a small copy of unsaved changes and a short undo history for your last few clips, and removes a generation's copies when you delete it. If storage does fill up, the message explains that your edits still save to your account, and ⋯ → Browser backups shows what is stored and frees what's already saved. ([#379](https://github.com/FujiwaraChoki/supoclip/pull/379))
- **Fixed:** When you queue several videos, they now start in the order you submitted them, and the next one starts as soon as the previous one finishes. Before, a video submitted earlier could keep waiting while later ones went ahead. ([#378](https://github.com/FujiwaraChoki/supoclip/pull/378))
- **Under the hood:** Media playback, downloads and uploads can prefer the independent storage replica to reduce transfer costs, while keeping the other provider as a backup. ([#376](https://github.com/FujiwaraChoki/supoclip/pull/376))

- **Improved:** When you connect claude.ai, ChatGPT or another app and your email isn't verified yet, the approval page sends the verification email itself, and the link brings you straight back to approve. Connection requests now stay open for 30 minutes. ([#375](https://github.com/FujiwaraChoki/supoclip/pull/375))
- **Under the hood:** We now measure the main steps from sign-up to a first video, a subscription and later renewals. Only the kind of step is recorded, never your links, files, instructions or captions. ([#370](https://github.com/FujiwaraChoki/supoclip/pull/370))
- **New:** Connect SupoClip to claude.ai, ChatGPT and other apps with custom connectors: add `https://mcp.supoclip.com/mcp`, sign in, and allow access. No key to copy. Each connection gets its own API key, listed in Settings → Agents & API, where you can revoke it to disconnect. ([#372](https://github.com/FujiwaraChoki/supoclip/pull/372))
- **Fixed:** The time left on a generation now includes downloading the chosen moments and rendering each clip, so it no longer says "less than a minute" while several minutes remain. ([#371](https://github.com/FujiwaraChoki/supoclip/pull/371))
- **Fixed:** The SupoClip MCP server at `mcp.supoclip.com` now works with clients that use the current MCP connection type, as well as older SSE clients, including ones already set up with the old address. When a connection fails, the error says what is missing, such as an API key or a placeholder that wasn't replaced. ([#368](https://github.com/FujiwaraChoki/supoclip/pull/368))
- **Improved:** Settings → Agents & API shows ready-to-copy setup for Claude Code, Cursor, Claude Desktop and a local server, with your new key filled in. ([#368](https://github.com/FujiwaraChoki/supoclip/pull/368))
- **Improved:** When an agent tries to make clips on an account without a paid plan or without minutes left, it gets a plain explanation and a link to choose a plan instead of a raw error. ([#368](https://github.com/FujiwaraChoki/supoclip/pull/368))
- **Under the hood:** Billing can keep existing subscriptions with their current payment account while preparing a new account, with separate payment recovery and refund handling. ([#367](https://github.com/FujiwaraChoki/supoclip/pull/367))

## 2026-11-10

- **Fixed:** With reduced motion enabled, the homepage and sign-in and sign-up forms now keep their contents as the page becomes interactive. ([#358](https://github.com/FujiwaraChoki/supoclip/pull/358))

- **Improved:** A studio export or clip preparation whose server stops unexpectedly is now retried or shown as failed within a few minutes, instead of staying in progress. ([#359](https://github.com/FujiwaraChoki/supoclip/pull/359))
- **Under the hood:** Video rendering can run on additional servers. Studio drafts and exports are kept in the database, and uploads, fonts and finished videos are shared through storage instead of one server's disk. ([#359](https://github.com/FujiwaraChoki/supoclip/pull/359))
- **Fixed:** When we can't verify a YouTube, Twitch or Kick video's length, the message explains that the stream may still be live and suggests using the completed recording. For YouTube, we check a second source for the length. If that check confirms a region restriction, we suggest uploading the video file. ([#356](https://github.com/FujiwaraChoki/supoclip/pull/356))
- **Fixed:** Submitting a video that is already queued or processing opens that generation instead of starting a second one. ([#354](https://github.com/FujiwaraChoki/supoclip/pull/354))
- **Under the hood:** Each account renders one video at a time by default, maintenance jobs run on their own worker, and a long queue wait is reported to error tracking. ([#354](https://github.com/FujiwaraChoki/supoclip/pull/354))

## 2026-11-08

- **Fixed:** Retrying a generation after a dropped connection no longer creates and charges a second one, and a video upload whose final step lost its answer no longer has to be sent again. ([#349](https://github.com/FujiwaraChoki/supoclip/pull/349))
- **Fixed:** Uploading a video from the iPhone app no longer fails when sending the file takes longer than five minutes. ([#348](https://github.com/FujiwaraChoki/supoclip/pull/348))

## 2026-11-07

- **Fixed:** TikTok publishing is paused for now, with a short note in Social settings, while an issue with TikTok is fixed. ([#343](https://github.com/FujiwaraChoki/supoclip/pull/343))

## 2026-11-06

- **Fixed:** When YouTube audio comes through the backup download route, the video's length is read correctly, so clips from its last minutes are no longer dropped. ([#333](https://github.com/FujiwaraChoki/supoclip/pull/333))
- **Under the hood:** New features can be switched on for the web and iPhone apps separately, without an update. ([#340](https://github.com/FujiwaraChoki/supoclip/pull/340))

## 2026-11-05

- **Fixed:** The homepage shows TikTok publishing and scheduling as available alongside YouTube, with updated pricing details and FAQ answers. Instagram remains marked as coming soon. ([#339](https://github.com/FujiwaraChoki/supoclip/pull/339))
- **Improved:** Generations show a short, varied notice when a video takes longer than usual. The notice survives a page refresh, replaces the time estimate during delays, and clears when processing continues. ([#336](https://github.com/FujiwaraChoki/supoclip/pull/336))
- **Improved:** Pro includes 10 AI edits per month and Creator includes 100. The editor shows the remaining allowance and reset date, and failed requests restore the edit. ([#335](https://github.com/FujiwaraChoki/supoclip/pull/335))
- **New:** A dedicated FAQ lists every supported spoken language and regional variant, with search and answers about language detection, captions, translation limits, and video processing. It is available in all six interface languages and linked from the homepage and footer. ([#334](https://github.com/FujiwaraChoki/supoclip/pull/334))
- **Under the hood:** Preview deployments use an upload timeout within the hosting platform's supported limit. ([#334](https://github.com/FujiwaraChoki/supoclip/pull/334))
- **Fixed:** Clips stitched together after cutting pauses no longer risk a frozen picture while the audio keeps playing. ([#333](https://github.com/FujiwaraChoki/supoclip/pull/333))
- **Under the hood:** Groundwork for new ways to turn a video into clips, not yet available to everyone. ([#333](https://github.com/FujiwaraChoki/supoclip/pull/333))
- **Improved:** The create screen keeps length, captions, framing, cleanup, and B-roll in one Settings menu, so the composer stays on one line. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **Improved:** The create screen remembers your captions, framing, cleanup, B-roll, length, and other settings on your account, and Settings has a one-click reset. Topics, instructions, and part counts still start fresh for each video. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **New:** A short, skippable tour walks you through new features once, on the real page, so you can find them without reading release notes. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **Fixed:** Long Chinese, Japanese, and Korean titles stay inside the frame instead of running off both edges. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **Fixed:** Clips no longer carry chapter markers or extra data tracks from an uploaded MKV file. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **Fixed:** Failed generations no longer show file paths or technical processing errors. ([#337](https://github.com/FujiwaraChoki/supoclip/pull/337))
- **Under the hood:** Updated sign-in, video-processing, and developer tools to address published security vulnerabilities. ([#338](https://github.com/FujiwaraChoki/supoclip/pull/338))

## 2026-11-03

- **Fixed:** YouTube videos blocked in the downloader's region can retry from a supported region while keeping saved transcripts and other download options available. Generation and editing explain any remaining regional restriction and suggest uploading the file or choosing another source. ([#332](https://github.com/FujiwaraChoki/supoclip/pull/332))
- **Fixed:** Retrying a failed generation keeps completed clips and your edits, reuses finished transcription and analysis, and generates only the missing clips. Temporary YouTube download failures get a limited automatic retry before falling back. ([#329](https://github.com/FujiwaraChoki/supoclip/pull/329))
- **Improved:** The recovery action is now called “Retry generation” instead of “Resume.” ([#329](https://github.com/FujiwaraChoki/supoclip/pull/329))

## 2026-10-31

- **New:** Download all of a generation's clips at once as a ZIP from the task page. The download starts right away and streams the original files. ([#321](https://github.com/FujiwaraChoki/supoclip/pull/321))
- **Improved:** The footer, terms, and privacy policy now identify the company operating SupoClip. ([#314](https://github.com/FujiwaraChoki/supoclip/pull/314))
- **New:** Switch between a light and dark theme from the sidebar (or the header on mobile). The app starts light and remembers your choice; the website and sign-in pages stay light. ([#312](https://github.com/FujiwaraChoki/supoclip/pull/312))

## 2026-10-29

- **Fixed:** A large video upload finishes once the file is stored, instead of waiting on a copy that can time out. Uploading the same file again reuses it. ([#306](https://github.com/FujiwaraChoki/supoclip/pull/306))

## 2026-10-28

- **Fixed:** When a YouTube download has to fall back to HLS audio, clips stay in the video's original language instead of an automatic dub or an audio-description track. ([#303](https://github.com/FujiwaraChoki/supoclip/pull/303))

## 2026-10-25

- **Fixed:** Deleting a generation no longer restores used video minutes, and every new video has its length verified before minutes are charged. ([#261](https://github.com/FujiwaraChoki/supoclip/pull/261))
- **Fixed:** Upgrading from Pro to Creator takes effect after the upgrade payment succeeds. If that payment is still open or does not go through, you stay on the plan you already paid for. ([#260](https://github.com/FujiwaraChoki/supoclip/pull/260))
- **Fixed:** Downloading a clip in a social format no longer waits on the whole re-encode, so a long export can finish instead of timing out. ([#258](https://github.com/FujiwaraChoki/supoclip/pull/258))
- **Fixed:** Copying an API key, a creator code, or a share link still works when the browser blocks the clipboard. If it cannot copy, the text is selected and a message tells you to copy it yourself. ([#257](https://github.com/FujiwaraChoki/supoclip/pull/257))
- **Under the hood:** A brief server error no longer clears the YouTube download notice or the What's new list, and those checks are not reported as crashes. ([#257](https://github.com/FujiwaraChoki/supoclip/pull/257))

## 2026-10-24

- **Fixed:** A YouTube video whose direct audio link is blocked is retried over HLS before a paid download. ([#250](https://github.com/FujiwaraChoki/supoclip/pull/250))
- **New:** The site is available in Bahasa Indonesia. ([#243](https://github.com/FujiwaraChoki/supoclip/pull/243))
- **Fixed:** Phone videos recorded in portrait no longer fail to render. ([#241](https://github.com/FujiwaraChoki/supoclip/pull/241))
- **Fixed:** Editing a clip keeps a split-screen or stacked layout instead of flattening it back to a single frame. ([#238](https://github.com/FujiwaraChoki/supoclip/pull/238))

## 2026-10-23

- **Improved:** Uploads can be as large as 4 GB. Video above 1080p or 60 fps is scaled down automatically before clipping. ([#220](https://github.com/FujiwaraChoki/supoclip/pull/220))
- **Improved:** Automatic vertical framing keeps more of the scene around the speaker, instead of cropping in on the face alone. ([#236](https://github.com/FujiwaraChoki/supoclip/pull/236))
- **Improved:** Clip analysis on Claude Sonnet uses the model's structured output, so a long video is more likely to come back with a full set of clips. ([ddbc537](https://github.com/FujiwaraChoki/supoclip/commit/ddbc53715c15fdba25d33f6ec4dfc45943b96476))
- **Under the hood:** When you submit a video link, a sanitized copy is written to the logs, including when the job is rejected. ([#235](https://github.com/FujiwaraChoki/supoclip/pull/235))

## 2026-10-22

- **New:** Reaction videos and two people talking over each other can be stacked in the vertical frame. ([#224](https://github.com/FujiwaraChoki/supoclip/pull/224))

## 2026-10-21

- **New:** Hosted plans are billed by hours of source video. Pro is $9.99/month for 10 hours at 720p, Creator is $24.99/month for 25 hours at 1080p, and yearly billing is two months free. Pro subscribers from before this change keep 1080p. ([#216](https://github.com/FujiwaraChoki/supoclip/pull/216))
- **Improved:** Pricing cards spell out how much video a plan includes, and the price stays inside the card. ([#225](https://github.com/FujiwaraChoki/supoclip/pull/225))
- **New:** Paste a Twitch or Kick link — a VOD or a clip — and those sources show up alongside YouTube. ([#227](https://github.com/FujiwaraChoki/supoclip/pull/227), [#228](https://github.com/FujiwaraChoki/supoclip/pull/228))
- **Improved:** Calls and talking-head videos are framed more carefully for a vertical crop. ([#217](https://github.com/FujiwaraChoki/supoclip/pull/217))
- **Fixed:** A clip that rewinds to set up the hook stays within 60 seconds, and a long hook title fits on screen. ([#221](https://github.com/FujiwaraChoki/supoclip/pull/221))
- **New:** The site and app are available in English, Spanish, Portuguese, German, and Chinese. ([#211](https://github.com/FujiwaraChoki/supoclip/pull/211))
- **Under the hood:** YouTube downloads hold up better when several jobs run at once, including through a residential proxy when one is configured. ([#218](https://github.com/FujiwaraChoki/supoclip/pull/218), [#223](https://github.com/FujiwaraChoki/supoclip/pull/223))

## 2026-10-20

- **Fixed:** After you edit a clip, the caption animation and the hook title from the original render stay in place. ([#210](https://github.com/FujiwaraChoki/supoclip/pull/210))

## 2026-10-18

- **Fixed:** The editor keeps karaoke captions from the generated clip, including the font, size, and position. ([#200](https://github.com/FujiwaraChoki/supoclip/pull/200))

## 2026-10-17

- **Under the hood:** YouTube downloads go through yt-dlp or Apify. ([#198](https://github.com/FujiwaraChoki/supoclip/pull/198))

## 2026-10-16

- **New:** Connect YouTube, TikTok, or Instagram to publish a clip and see how those posts perform. ([#98](https://github.com/FujiwaraChoki/supoclip/pull/98))
- **Improved:** The library groups each generation with its original video, and an uploaded file keeps its filename. ([#197](https://github.com/FujiwaraChoki/supoclip/pull/197))
- **New:** A self-hosted install can use its own YouTube download service. ([#196](https://github.com/FujiwaraChoki/supoclip/pull/196))
- **Under the hood:** If the first YouTube download does not check out, SupoClip can try another one within the same limit. ([#195](https://github.com/FujiwaraChoki/supoclip/pull/195))

## 2026-10-15

- **Under the hood:** Clips and uploads are stored durably and removed when you delete them. ([#186](https://github.com/FujiwaraChoki/supoclip/pull/186))

## 2026-10-14

- **Improved:** The generation page shows while a video is still importing, then clears that note once it is ready. ([#189](https://github.com/FujiwaraChoki/supoclip/pull/189), [#190](https://github.com/FujiwaraChoki/supoclip/pull/190))

## 2026-10-13

- **New:** A public status page shows whether SupoClip is up. ([0aab079](https://github.com/FujiwaraChoki/supoclip/commit/0aab079))
- **Fixed:** Closing a video stops the transfer instead of leaving it running. ([#187](https://github.com/FujiwaraChoki/supoclip/pull/187))

## 2026-10-12

- **Fixed:** Caption templates use the real TikTok Sans Bold and THEBOLDFONT, and oversized caption styles are smaller. ([#185](https://github.com/FujiwaraChoki/supoclip/pull/185))

## 2026-10-11

- **New:** Clips open on a short hook, then cut to the sentence where the moment actually starts. ([#174](https://github.com/FujiwaraChoki/supoclip/pull/174))
- **Improved:** Long pauses are tightened so a clip keeps moving. ([#173](https://github.com/FujiwaraChoki/supoclip/pull/173))
- **Improved:** On a wide shot with several people, the crop follows whoever is speaking. ([#175](https://github.com/FujiwaraChoki/supoclip/pull/175))
- **Improved:** A long video is reviewed in sections, then the best moments are ranked together. ([#176](https://github.com/FujiwaraChoki/supoclip/pull/176))
- **Fixed:** Face tracking works again, so a vertical crop can stay on the person. ([#177](https://github.com/FujiwaraChoki/supoclip/pull/177))
- **Improved:** Upscaled vertical crops look sharper. ([#172](https://github.com/FujiwaraChoki/supoclip/pull/172))
- **Improved:** Each video produces at most 10 clips. ([#181](https://github.com/FujiwaraChoki/supoclip/pull/181))
- **New:** The home page and the demo play a new set of podcast clips. ([#182](https://github.com/FujiwaraChoki/supoclip/pull/182))
- **New:** Checkout accepts a creator promo code. ([#183](https://github.com/FujiwaraChoki/supoclip/pull/183))
- **New:** The app can show an announcement from the SupoClip team. ([#179](https://github.com/FujiwaraChoki/supoclip/pull/179))
- **Improved:** The home page includes the Product Hunt badge. ([#184](https://github.com/FujiwaraChoki/supoclip/pull/184))
- **Fixed:** If every clip fails to render, the job is marked failed instead of looking finished. A job that never starts does not use your monthly video allowance. ([#169](https://github.com/FujiwaraChoki/supoclip/pull/169), [#170](https://github.com/FujiwaraChoki/supoclip/pull/170), [#171](https://github.com/FujiwaraChoki/supoclip/pull/171))

## 2026-10-10

- **New:** The creator program is open. Apply, share your code, and your audience gets 20% off for 3 months. Approved creators get Pro. ([#165](https://github.com/FujiwaraChoki/supoclip/pull/165))
- **Improved:** Pricing explains that self-hosting is free, next to the hosted plans. ([#166](https://github.com/FujiwaraChoki/supoclip/pull/166))
- **Improved:** Affiliate is linked from the top of the site and the footer. ([#168](https://github.com/FujiwaraChoki/supoclip/pull/168))

## 2026-10-06

- **Improved:** Captions detect the spoken language, stay lined up with the audio, and use fonts that cover more languages. ([#163](https://github.com/FujiwaraChoki/supoclip/pull/163))

## 2026-10-05

- **New:** A demo page and practical guides cover clipping, self-hosting, and how SupoClip compares with other tools. ([#160](https://github.com/FujiwaraChoki/supoclip/pull/160))

## 2026-10-04

- **Improved:** Upgrade prompts explain what the next plan adds, and you can move from Pro to Creator without starting a new subscription. ([#159](https://github.com/FujiwaraChoki/supoclip/pull/159))

## 2026-10-03

- **New:** You can delete your account from Settings. ([#158](https://github.com/FujiwaraChoki/supoclip/pull/158))
- **New:** If you forget your password, you can reset it by email. ([#157](https://github.com/FujiwaraChoki/supoclip/pull/157))

## 2026-10-02

- **Fixed:** A transcription that stalls gives up instead of waiting forever, and the app can tell when the worker is down. ([#155](https://github.com/FujiwaraChoki/supoclip/pull/155))
- **Under the hood:** Self-hosted installs can build a CPU-only image and keep the sign-in addresses they already use. ([#153](https://github.com/FujiwaraChoki/supoclip/pull/153), [#154](https://github.com/FujiwaraChoki/supoclip/pull/154))
