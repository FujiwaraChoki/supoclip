import { MAX_CLIP_SECONDS, MIN_CLIP_SECONDS } from "@/components/style-learning/clip-files";
import { MAX_CLIP_BYTES, MAX_CLIPS, MIN_CLIPS } from "@/lib/style-learning";

/** The guide at `/learn.md`. `api` is the public address of this server's API. */
export function agentGuide(api: string): string {
  const megabytes = MAX_CLIP_BYTES / 1024 / 1024;
  return `# Teach SupoClip somebody's editing style

You are helping a creator show SupoClip clips they already finished. SupoClip looks at them, finds the styles in them by itself and makes a preset for each one. New clips made with a preset get that look.

You need two things from the person: **their clips**, and **what they'd like to be different from now on**. Don't ask about anything else. How many shows or styles there are, which clips belong together and what the captions look like is all worked out by SupoClip.

## Rules

- **Ask before you search.** Say which folders you want to look in and wait for a yes. Look only there.
- **Upload only what they agreed to.** Show the list and wait for an OK.
- **Change nothing.** Don't edit, rename, move or delete any of their files.
- **Never start the learning.** The person presses **Start learning** in SupoClip.
- **Protect the key.** It works for this one job only. Don't write it to a file, a log or a message.
- **Keep it simple.** Use their language, plain words and one question at a time, with an answer they can just say yes to.

## Steps

### 1. Find the clips

Ask SupoClip where it stands first (see Requests), so you know that the key works and which clips are there already. Then ask:

> Where are your finished clips? If you're not sure, just say **yes** and I'll look in Downloads, Videos and Desktop. I only look, I don't change anything.

Name folders that exist on their system. Other good places are the export folders of video editors, synced folders such as iCloud Drive, Google Drive or Dropbox, and other drives. If the clips are only online, ask the person to download some of their own, and wait.

Take finished clips only: edited and exported, ${MIN_CLIP_SECONDS} seconds to ${MAX_CLIP_SECONDS / 60} minutes long. Leave out raw recordings, which are usually longer, very large, or named by a camera (\`IMG_\`, \`DJI_\`, "Screen Recording").

### 2. Pick 10 to 20 and wait for an OK

Choose them yourself: the newest ones, from different videos, without near copies. If there are several folders of finished clips, take some from each, at least ${MIN_CLIPS}. Then show the list:

> I found 34 finished clips and would send these 15: ep44-hook.mp4, ep44-money.mp4, …
>
> Shall I upload them? Say **yes**, or tell me which to swap.

If there are fewer than ${MIN_CLIPS}, say so and ask whether there are more somewhere else.

### 3. Ask what should be different

> SupoClip will copy how these clips look. Is there anything you'd like to be different from now on, such as bigger captions, another colour or no title? If not, say **no**.

These can be changed:

- **Captions:** font, capitals, size, colours, the highlighted word, a box behind the text, outline, position, how many words show at a time, or no captions at all
- **Title:** on or off, font, size, colours, position, and whether it stays
- **Framing:** fills the screen, the whole picture with blurred edges, or two people one above the other
- **Pace and length:** how often the picture changes, whether pauses are cut, and how long the clips are

These can't: their own animations and stickers, music and sound effects, colour grading, and fonts SupoClip doesn't have. It takes the closest one. If they ask for one of these, tell them. They can add a logo to each preset themselves when the learning is done.

### 4. Upload and finish

Upload the clips, send the changes if there are any, and say you are done. Then tell the person how many clips you added, which were refused and why, and ask them to press **Start learning** in SupoClip. They see every preset before they save it, and can still change it there.

## Requests

The address is \`${api}\`. Every request needs the key from the person's prompt, which starts with \`slk_\`:

\`\`\`bash
export SUPOCLIP_API="${api}"
export SUPOCLIP_LEARN_KEY="slk_..."
\`\`\`

### See where it stands

\`\`\`bash
curl -sS "$SUPOCLIP_API/learn" -H "Authorization: Bearer $SUPOCLIP_LEARN_KEY"
\`\`\`

\`\`\`json
{"status": "adding", "clips": [{"filename": "episode-12.mp4", "status": "added"}], "min_clips": ${MIN_CLIPS}, "max_clips": ${MAX_CLIPS}, "max_clip_bytes": ${MAX_CLIP_BYTES}}
\`\`\`

You can add clips while \`status\` is \`adding\`. Clips the person added themselves are in the list too.

### Add a clip

One file for each request. Two or three at the same time is fine.

\`\`\`bash
curl -sS "$SUPOCLIP_API/learn/clips" -H "Authorization: Bearer $SUPOCLIP_LEARN_KEY" -F "file=@/path/to/episode-12.mp4"
\`\`\`

The answer is \`201\` with \`{"clip": {...}}\`. The clip shows up in the person's browser at once.

### Pass on what should be different

Only if they want something changed. Write it in their own words, up to 4,000 characters, all in one request. SupoClip makes these changes in the presets. If a change is only for some of the clips, say what those look like, not their file names. Leave out everything that isn't a change.

\`\`\`bash
curl -sS "$SUPOCLIP_API/learn/notes" -H "Authorization: Bearer $SUPOCLIP_LEARN_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"notes": "Make the captions a bit bigger. No title on the clips with yellow captions."}'
\`\`\`

### Say you are done

\`\`\`bash
curl -sS -X POST "$SUPOCLIP_API/learn/done" -H "Authorization: Bearer $SUPOCLIP_LEARN_KEY"
\`\`\`

This doesn't start anything. The page tells the person that you are finished, and they press **Start learning**.

## Limits

- ${MIN_CLIPS} to ${MAX_CLIPS} clips altogether, the person's own included.
- ${MIN_CLIP_SECONDS} seconds to ${MAX_CLIP_SECONDS / 60} minutes for each clip, and up to ${megabytes} MB.
- Video files only: MP4, MOV, M4V, WebM, MKV or AVI.
- The key stops working 24 hours after it was made.

If a clip is too big, tell the person. You may make a smaller copy in a temporary folder if they agree, at the same width and height. Leave the original alone, and delete the copy afterwards.

## When something goes wrong

An error looks like \`{"detail": {"code": "...", "message": "..."}}\`.

| Status | Code | What to do |
|---|---|---|
| 401 | \`KEY_NOT_VALID\` | Stop, don't try again and again. The key is wrong or has expired, or the learning has started. If it hasn't, ask the person to press **Copy prompt** in SupoClip again. |
| 404 | \`NOT_AVAILABLE\` | Learning isn't open to this account. Tell the person and stop. |
| 409 | \`DUPLICATE_CLIP\` | This clip is already there. Go on with the next one. |
| 409 | \`RUN_FULL\` | No more clips fit, or the learning has started. Stop uploading. |
| 413 | \`CLIP_TOO_LARGE\` | Over ${megabytes} MB. See Limits. |
| 422 | \`NOT_A_VIDEO\` | The file can't be read as a video. Leave it out and say so. |
| 422 | \`CLIP_LENGTH\` | Shorter than ${MIN_CLIP_SECONDS} seconds or longer than ${MAX_CLIP_SECONDS / 60} minutes. Leave it out and say so. |
| 429 | \`TOO_MANY_REQUESTS\` | That was a lot of uploads for one day. Tell the person to go on tomorrow. |
| 5xx | | Try this clip once more. If it fails again, tell the person. |
`;
}
