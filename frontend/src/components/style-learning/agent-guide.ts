import { MAX_CLIP_SECONDS, MIN_CLIP_SECONDS } from "@/components/style-learning/clip-files";
import { MAX_CLIP_BYTES, MAX_CLIPS, MIN_CLIPS } from "@/lib/style-learning";

/** The guide at `/learn.md`. `api` is the public address of this server's API. */
export function agentGuide(api: string): string {
  const megabytes = MAX_CLIP_BYTES / 1024 / 1024;
  return `# Teach SupoClip somebody's editing style

You are helping a person show SupoClip clips they already made. SupoClip finds the styles in them and makes a preset for each one. Your part is to find the right clips, upload them and pass on what the person told you. The person watches the clips arrive in their browser and starts the learning themselves.

## Rules

- Upload only files the person named or said yes to. Don't add others because they look similar.
- Say what you are doing before you do it: where you look, which files you will send, and when you are done.
- Ask one question at a time and wait for the answer.
- Change, move or delete nothing on their computer.
- The key works for this one job only. Don't write it to a file, a log or a message.

## Steps

1. Ask where the finished clips are. Finished means edited and exported, with the captions and titles on them. Raw recordings teach nothing.
2. Ask which ones look the way they want now, whether they belong to different shows, and what they would change.
3. Pick 10 to 20 clips. Every style needs at least ${MIN_CLIPS}. Take several of each look, and newer ones before older ones.
4. Show the list of files and wait for an OK.
5. Check the key, upload the clips, send the notes and say you are done, as below.
6. Tell the person how many clips you added, and ask them to press **Start learning** in SupoClip.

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

### Pass on what they told you

In the person's own language and close to their words, up to 4,000 characters: which shows there are, which clips belong to which, what they like and what they would change. Send all of it in one request.

\`\`\`bash
curl -sS "$SUPOCLIP_API/learn/notes" -H "Authorization: Bearer $SUPOCLIP_LEARN_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"notes": "Two shows. The newest clips look the way I want. Titles should be shorter."}'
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

If a clip is too big, tell the person. You may make a smaller copy in a temporary folder if they agree, at the same width and height. Leave the original alone.

## When something goes wrong

An error looks like \`{"detail": {"code": "...", "message": "..."}}\`.

| Status | Code | What to do |
|---|---|---|
| 401 | \`KEY_NOT_VALID\` | The key is wrong or has expired, or the learning has started. If it hasn't, ask the person to press **Copy prompt** in SupoClip again. |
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
