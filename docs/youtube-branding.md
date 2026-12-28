# YouTube branding

Wherever the UI shows YouTube it uses `frontend/src/components/youtube-icon.tsx`. It draws the official icon
only at YouTube's minimum size, and the name "YouTube" everywhere smaller. `SocialProviderIcon` and
`VideoSourceIcon` hand YouTube to it. `YouTubeSmallIcon` is the one way to show the icon small.

- **Artwork:** the "Digital" PNGs from YouTube's brand resources (<https://brand.youtube/youtube-icon>)
  sit unmodified in `frontend/public/brand/youtube/` (red, white, almost black). A test pins their SHA-256.
  Never recolour, rotate, stretch, crop, shadow or outline them.
- **Clear space:** each file's artboard already carries one triangle of clear space on every side. Draw the
  whole image; keep other elements out of its box.
- **Size:** `size` is the height of the red artwork. The brand page sets 100px as the minimum height for
  digital use (`YOUTUBE_ICON_MIN_SIZE`). Rows, badges, chips and tiles have no room for that, so below it
  (the default) the component writes the name "YouTube" in the surrounding text style instead. Pass
  `labelled` where the name is already printed next to the spot; it then draws nothing. Never shrink the icon.
- **Small sizes:** YouTube's API branding guidelines
  (<https://developers.google.com/youtube/terms/branding-guidelines>) allow the icon from 12px in YouTube Data API
  implementations, using their separate small-use files. `YouTubeSmallIcon` draws those (14px and 22px red, also
  pinned by the test) at exactly the height each was made for, always as a link to YouTube. Use it on plain white,
  upright and uncovered, with about half its height free on every side. The landing page's source tiles use it.
  The empty link field on the Create page and the headings on Social accounts draw it bare (`href={null}`): no tile,
  no link, right next to the other logos. That is a product choice that goes past the guidelines above.
- **Link back:** the icon (and the written name) is a link. Pass `href` for the video or channel a row is about (`external_url`,
  `connectionProfileUrl`), `null` only inside a parent that is already a link or button.
- **Names:** "YouTube" for the platform and accounts; "YouTube Shorts" only where the text is about Shorts.
- iOS follows the same rules (`SocialMarkYouTube` asset in the iOS repo).
