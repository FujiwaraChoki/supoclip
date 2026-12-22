# Landing page A/B test

The landing page has two versions:

| Version | What the visitor gets | Code |
|---|---|---|
| `control` | The page as it was before the test | `components/landing-page.tsx` |
| `combined` | A link field and a raw-to-finished demo first, then three steps, real clips, the editor, weekly posting, prices and questions. About half as long as `control` | `components/landing-combined/` |

The test tells us whether to replace today's page.

## How it works

- `LANDING_EXPERIMENT` (frontend container, read on every request, no rebuild) holds the split:
  `control:50,combined:50`. Unset, empty or malformed means no test: everyone sees `control` and nothing is counted.
- The server picks the version (`lib/landing-experiment.ts`), so nobody sees one page swap for another. It is kept in
  the `supoclip_landing` cookie for 90 days. A version that leaves the split is drawn again.
- `landing_viewed` is sent once per page load, only for signed-out visitors, with `variant` and
  `$feature/landing-page`. PostHog uses it as the exposure event; PostHog does not decide who sees what.
- `/?landing=combined` and `/?landing=control` preview a version. Previews set no cookie and are not counted.

## The PostHog experiment

| Setting | Value |
|---|---|
| Flag key | `landing-page` |
| Variants | `control` (50%), `combined` (50%), matching `LANDING_EXPERIMENT` |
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

Changing the shares while the test runs skews the result; start a new experiment instead.

## The demo

`episode.ts` names the footage. `demo.mp4` holds the original picture and three real SupoClip renders of the same seconds
side by side, so the tabs switch without losing a frame. The scores, the marks on the timeline and the posting times are
illustrative. The sign-up and star counts in `landing.tsx` are rounded down; update them there. The clips from Blender talks
are CC BY 3.0 and must keep their credit line.
