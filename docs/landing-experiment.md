# Landing page A/B test

The landing page has three versions. The running test compares `combined` (B) with `footage` (the new A):

| Version | What the visitor gets | Code |
|---|---|---|
| `control` | The page as it was before the first test. It lost that test, and is now only shown while no test runs | `components/landing-page.tsx` |
| `combined` | A link field and a raw-to-finished demo first, then three steps, real clips, the editor, weekly posting, prices and questions. About half as long as `control` | `components/landing-combined/` |
| `footage` | A real podcast episode under the link field is cut into three pieces, and each piece turns over into a finished clip. Sign-up opens in a dialog on the page, with the pasted video in view. Then one clip with all its edits laid out in time, everything the episodes became, the five kinds of clips, a logo to drag across a show's clips, the editor, live clipping, the agent and the calendar, a list of the rest, the apps, prices and questions | `components/landing-footage/` |

## Tests so far

| Test | PostHog key | Ran | Result |
|---|---|---|---|
| `control` against `combined` | `landing-page` | 22 to 31 December 2026 | `combined` clearly got more sign-ups |
| `combined` against `footage` | `landing-page-2` | from 31 December 2026 | running |

The first test was ended after nine of its planned fourteen days to make room for the second.

## How it works

- `LANDING_EXPERIMENT` (frontend container, read on every request, no rebuild) holds the split:
  `combined:50,footage:50`. Unset, empty or malformed means no test: everyone sees `control` and nothing is counted.
- The server picks the version (`lib/landing-experiment.ts`), so nobody sees one page swap for another. It is kept in
  the `supoclip_landing_2` cookie for 90 days. A version that leaves the split is drawn again.
- `landing_viewed` is sent once per page load, only for signed-out visitors, with `variant` and
  `$feature/landing-page-2`. PostHog uses it as the exposure event; PostHog does not decide who sees what.
- `/?landing=control`, `/?landing=combined` and `/?landing=footage` preview a version. Previews set no cookie and are not counted.

## The PostHog experiment

| Setting | Value |
|---|---|
| Flag key | `landing-page-2` |
| Variants | `combined` (50%, the baseline), `footage` (50%), matching `LANDING_EXPERIMENT` |
| Exposure | Custom event `landing_viewed` |
| Primary metric | Funnel: `landing_viewed` → `signup_completed` |
| Secondary | `task_created` (made a clip), `checkout_started` |
| Watch | `subscription_started`: too rare to decide the test, but it should not drop |

Decide before starting how long it runs and stick to it: at least two full weeks, so every weekday counts twice.
Looking early and stopping at the first good day finds winners that aren't there.

## Start, stop, finish

1. Deploy, open both previews, then set `LANDING_EXPERIMENT` and restart the frontend.
2. Check that `landing_viewed` arrives for both versions in roughly equal shares, then launch the experiment in PostHog.
3. To stop, clear `LANDING_EXPERIMENT`: everyone is back on `control` at the next request.
4. When a version wins, make it the default and delete the other, its copy (`marketing.combined` belongs to `combined`) and this setting.

Changing the shares while the test runs skews the result; start a new experiment instead. A new experiment gets a new
`LANDING_EXPERIMENT_KEY` and `LANDING_COOKIE`: with the old cookie, the version that stays would keep all its returning
visitors and the new one would get none.

## The `footage` version

- `landing_signup_opened` (`with_link`) is sent when its sign-up dialog opens. The other versions send people to `/sign-up`
  instead, so compare the versions on `landing_viewed` → `signup_completed`, and check `task_created` too.
- It draws its prices with `landing-combined/pricing-section.tsx`, and the editor, the live stream and the calendar with parts of
  `components/landing/`. Move those files before deleting the version they belong to.
- `*-mid.webp` are pictures from the middle of a clip, without its title, for the smaller drawings.
- `components/landing-footage/episodes.ts` lists the episodes, their clips and the edits shown in the timeline; the files are in
  `public/clips/landing/`. The clips are unretouched SupoClip output with edits set to Bold, on an account with Fleece, scaled to
  540x960; the longest are shortened. Accounts without Fleece get another look: the page says so, and the line has to go once every account has it.
- The episodes belong to The Joe Rogan Experience. The page credits the show and says SupoClip is not affiliated with it. To take
  the footage down, remove the episode from `episodes.ts` and delete its files.

## The demo

`episode.ts` names the footage. `demo.mp4` holds the original picture and three real SupoClip renders of the same seconds
side by side, so the tabs switch without losing a frame. The scores, the marks on the timeline and the posting times are
illustrative. The sign-up and star counts in `landing.tsx` are rounded down; update them there. The clips from Blender talks
are CC BY 3.0 and must keep their credit line.
