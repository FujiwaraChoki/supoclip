# YouTube branding

Wherever the UI shows YouTube it uses `frontend/src/components/youtube-icon.tsx`. It draws the official icon
only at YouTube's minimum size, and the name "YouTube" everywhere smaller. `SocialProviderIcon` and
`VideoSourceIcon` hand YouTube to it.

- **Artwork:** the three "Digital" PNGs from YouTube's brand resources (<https://brand.youtube/youtube-icon>)
  sit unmodified in `frontend/public/brand/youtube/` (red, white, almost black). A test pins their SHA-256.
  Never recolour, rotate, stretch, crop, shadow or put them on a tile or border.
- **Clear space:** each file's artboard already carries one triangle of clear space on every side. Draw the
  whole image; keep other elements out of its box.
- **Size:** `size` is the height of the red artwork. The brand page sets 100px as the minimum height for
  digital use (`YOUTUBE_ICON_MIN_SIZE`). Rows, badges, chips and tiles have no room for that, so below it
  (the default) the component writes the name "YouTube" in the surrounding text style instead. Pass
  `labelled` where the name is already printed next to the spot; it then draws nothing. Never shrink the icon.
- **Link back:** the icon (and the written name) is a link. Pass `href` for the video or channel a row is about (`external_url`,
  `connectionProfileUrl`), `null` only inside a parent that is already a link or button.
- **Names:** "YouTube" for the platform and accounts; "YouTube Shorts" only where the text is about Shorts.
- iOS follows the same rules (`SocialMarkYouTube` asset in the iOS repo).
