import { stat } from "node:fs/promises";
import { FleeceError } from "../errors.ts";
import type { ProbeInfo } from "../types.ts";
import { PIXEL_LIMIT, runFfprobe } from "./ffmpeg.ts";

/** ProbeInfo plus what the filter graph needs to know. */
export interface MediaDetails extends ProbeInfo {
  /** The format has no index, so a seek may land after the keyframe that was meant. */
  noIndex: boolean;
  /** Stream index of the picture; cover art does not count. */
  videoStream: number;
  alpha: boolean;
  /** swscale name of the YUV matrix, and the range. */
  matrix: "bt709" | "bt601" | "bt2020";
  range: "tv" | "pc";
  /** Size of the frames FFmpeg decodes: rotation applied, pixels not yet square. */
  frameWidth: number;
  frameHeight: number;
}

interface ProbeStream {
  index: number;
  codec_type: string;
  width?: number;
  height?: number;
  pix_fmt?: string;
  sample_aspect_ratio?: string;
  avg_frame_rate?: string;
  r_frame_rate?: string;
  color_space?: string;
  color_range?: string;
  color_transfer?: string;
  duration?: string;
  disposition?: { attached_pic?: number };
  side_data_list?: { rotation?: number }[];
}

const FIELDS = "stream=index,codec_type,width,height,pix_fmt,sample_aspect_ratio,avg_frame_rate,r_frame_rate,color_space,color_range,color_transfer,duration:"
  + "stream_disposition=attached_pic:stream_side_data=rotation:format=format_name,duration";

/** FFmpeg reads "p%d.png" as a series, and would open p1.png next to it: a file nobody has checked. */
const SERIES = /%(\d*d|[*?[{])/;

const ratio = (text = "0/0"): number => {
  const [a, b] = text.split(/[/:]/).map(Number);
  return a && b ? a / b : 0;
};

const unreadable = (code: string, path: string, message: string, fix: string) =>
  new FleeceError({ code, severity: "error", where: path, message, fix });

/** Size, length and tracks of a media file. Width and height are as displayed: rotated, with square pixels. */
export async function probe(path: string): Promise<ProbeInfo> {
  const { duration, width, height, fps, hasAudio, hasVideo, hdr, rotation, still } = await probeDetails(path);
  return { duration, width, height, fps, hasAudio, hasVideo, hdr, rotation, still };
}

export async function probeDetails(path: string): Promise<MediaDetails> {
  if (!(await stat(path).catch(() => undefined))?.isFile()) {
    throw unreadable("media-not-found", path, "There is no such file.", "Correct the path; relative paths start at the project file.");
  }
  if (SERIES.test(path)) {
    throw unreadable("media-not-allowed", path, 'FFmpeg would take this name for a series of pictures, because of the "%" in it.', 'Rename the file without "%".');
  }
  const json = await runFfprobe(path, ["-of", "json", "-show_entries", FIELDS]).catch((error: unknown) => {
    if (!(error instanceof FleeceError) || error.problems[0]!.code !== "ffmpeg-failed") throw error;
    const { message } = error.problems[0]!;
    if (message.includes("not on whitelist")) throw unreadable("media-not-allowed", path, "This is not a video, picture or sound file that Fleece can use.", "Export it as MP4 (H.264 and AAC), JPEG, PNG or WAV.");
    throw unreadable("media-unreadable", path, message, "Check that the file is complete and plays, or export it again as MP4 (H.264 and AAC).");
  });
  const { format, streams } = JSON.parse(json) as { format: { format_name: string; duration?: string }; streams: ProbeStream[] };
  const names = format.format_name.split(",");
  const still = names.some((name) => name === "image2" || (name.endsWith("_pipe") && name !== "gif_pipe"));
  const video = streams.find((s) => s.codec_type === "video" && s.width !== undefined && !s.disposition?.attached_pic);
  // FFmpeg refuses to look at a picture over the limit, and then its size is 0.
  if (video && (video.width! * video.height! > PIXEL_LIMIT || video.width === 0)) {
    throw unreadable("media-too-big", path, `The picture is larger than ${Math.sqrt(PIXEL_LIMIT)} x ${Math.sqrt(PIXEL_LIMIT)} pixels, or its size cannot be read.`, "Make it smaller first. The video itself has 1080 x 1920 pixels.");
  }
  const hasAudio = streams.some((s) => s.codec_type === "audio");
  if (!video && !hasAudio) {
    throw unreadable("media-unreadable", path, "The file has no picture and no sound.", "Export it again as MP4 (H.264 and AAC).");
  }

  const turned = still ? await photoRotation(path) : video?.side_data_list?.find((d) => d.rotation !== undefined)?.rotation;
  const rotation = (((turned ?? 0) % 360) + 360) % 360;
  const sideways = rotation % 180 === 90;
  const [w, h] = [video?.width ?? 0, video?.height ?? 0];
  const squareWidth = Math.round(w * (ratio(video?.sample_aspect_ratio) || 1));
  const matrix = video?.color_space;
  const pixels = video?.pix_fmt ?? "";
  return {
    duration: still ? 0 : Number(format.duration ?? video?.duration ?? (await lastPacket(path))),
    width: sideways ? h : squareWidth,
    height: sideways ? squareWidth : h,
    fps: still ? 0 : ratio(video?.avg_frame_rate) || ratio(video?.r_frame_rate),
    hasAudio,
    hasVideo: !!video,
    hdr: video?.color_transfer === "smpte2084" || video?.color_transfer === "arib-std-b67",
    rotation,
    still,
    noIndex: names.some((name) => name === "mpegts" || name === "mpeg"),
    videoStream: video?.index ?? -1,
    alpha: /^(rgba|bgra|argb|abgr|yuva|gbrap|ya\d|pal8)/.test(pixels),
    // Untagged files: SD was made for BT.601 and HD for BT.709. FFmpeg alone would assume 601 for all of them.
    matrix: matrix === "bt709" ? "bt709" : matrix?.startsWith("bt2020") ? "bt2020" : matrix && matrix !== "unknown" && matrix !== "gbr" ? "bt601" : h >= 720 && !still ? "bt709" : "bt601",
    range: video?.color_range === "pc" || /^(yuvj|rgb|bgr|gbr|argb|abgr|pal8)/.test(pixels) ? "pc" : "tv",
    frameWidth: sideways ? h : w,
    frameHeight: sideways ? w : h,
  };
}

/** Frames `from` up to but not including `to`, and the rows that are used during them. */
export interface Band { from: number; to: number; top: number; bottom: number }

/** What src/capture notes in its movies. Any other picture or movie has no such note, and all of it counts. */
export async function overlayBands(path: string): Promise<Band[] | undefined> {
  const { format } = JSON.parse(await runFfprobe(path, ["-of", "json", "-show_entries", "format_tags=comment"])) as { format: { tags?: { comment?: string } } };
  const comment = format.tags?.comment;
  return comment?.startsWith('{"bands":') ? (JSON.parse(comment) as { bands: Band[] }).bands : undefined;
}

/** Phones write how a photo was held into its EXIF data. FFmpeg turns the photo, but ffprobe only says so with the decoded frame. */
async function photoRotation(path: string): Promise<number | undefined> {
  const json = await runFfprobe(path, ["-of", "json", "-read_intervals", "%+#1", "-show_entries", "frame_side_data=rotation"]);
  const { frames } = JSON.parse(json) as { frames?: { side_data_list?: { rotation?: number }[] }[] };
  return frames?.[0]?.side_data_list?.find((d) => d.rotation !== undefined)?.rotation;
}

/** Browser recordings do not say how long they are, so the packets have to. */
async function lastPacket(path: string): Promise<number> {
  let longest = 0, rest = "";
  await runFfprobe(path, ["-of", "csv=p=0", "-show_entries", "packet=pts_time"], (text) => {
    const lines = (rest + text).split("\n");
    rest = lines.pop()!;
    for (const line of lines) longest = Math.max(longest, Number.parseFloat(line) || 0);
  });
  return longest;
}
