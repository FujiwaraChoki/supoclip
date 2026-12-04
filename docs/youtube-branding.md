# YouTube branding

Wherever the UI shows YouTube it uses `frontend/src/components/youtube-icon.tsx`, which draws the official
icon and nothing else. `SocialProviderIcon` and `VideoSourceIcon` hand YouTube to it.

- **Artwork:** the three "Digital" PNGs from YouTube's brand resources (<https://brand.youtube/youtube-icon>)
  sit unmodified in `frontend/public/brand/youtube/` (red, white, almost black). A test pins their SHA-256.
  Never recolour, rotate, stretch, crop, shadow or put them on a tile or border.
- **Clear space:** each file's artboard already carries one triangle of clear space on every side. Draw the
  whole image; keep other elements out of its box.
- **Size:** `size` is the height of the red artwork. The brand page lists 100px as the minimum height for
  digital use; the app draws it at 20px or more (`YOUTUBE_ICON_MIN_SIZE`), which needs reviewer confirmation.
- **Link back:** the icon is a link. Pass `href` for the video or channel a row is about (`external_url`,
  `connectionProfileUrl`), `null` only inside a parent that is already a link or button.
- **Names:** "YouTube" for the platform and accounts; "YouTube Shorts" only where the text is about Shorts.
- iOS follows the same rules (`SocialMarkYouTube` asset in the iOS repo).
