import { extname } from "node:path";
import type { Box, FocusKey, ResolvedVideo } from "../types.ts";

/**
 * Footage and B-roll as plain elements behind the layers. This is a stand-in for scrubbing in a browser: FFmpeg draws
 * the real thing. The runtime places the crop, because only the browser knows the size of the decoded picture.
 */
export function footageHtml(video: ResolvedVideo, assets: Record<string, string>): string {
  const height = video.height / video.scale;
  const paths = new Map<string, string>();
  const url = (file: string): string => {
    let path = paths.get(file);
    if (!path) paths.set(file, (path = `/footage/${paths.size}${extname(file).toLowerCase()}`));
    assets[path] = file;
    return path;
  };

  const slot = (tag: "video" | "img", file: string, box: Box, data: Record<string, unknown>): string =>
    `<div class="footage" data-shot='${JSON.stringify(data)}' style="left:${box.x}px;top:${box.y}px;width:${box.w}px;height:${box.h}px"><${tag} src="${url(file)}"${tag === "video" ? ' muted playsinline preload="auto"' : ""}></${tag}></div>`;

  const clips = video.clips.flatMap((clip) => {
    const shot = (focus: FocusKey[]) => ({ start: clip.start, end: clip.end, from: clip.from, speed: clip.speed, contain: clip.layout === "fit", focus });
    const full = { x: 0, y: 0, w: 1080, h: height };
    if (clip.layout !== "split") return [slot("video", clip.path, full, shot(clip.focus))];
    const half = { ...full, h: height / 2 };
    return [slot("video", clip.path, half, shot(clip.focus)), slot("video", clip.path, { ...half, y: half.h }, shot(clip.focus2))];
  });
  const media = video.media.map((item) => {
    const zoom = (t: number, z: number): FocusKey => ({ t, x: 0.5, y: 0.5, zoom: z });
    const focus = [zoom(item.start, Math.max(1, 1 - item.push)), zoom(item.end, 1 + Math.max(0, item.push))];
    return slot(item.kind === "video" && !/\.gif$/i.test(item.path) ? "video" : "img", item.path, item.box, { start: item.start, end: item.end, from: item.from, speed: 1, contain: item.fit === "contain", steady: true, focus });
  });
  return [...clips, ...media].join("\n") + "\n";
}
