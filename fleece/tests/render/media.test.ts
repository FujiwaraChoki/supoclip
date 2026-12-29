import assert from "node:assert/strict";
import { copyFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { PngMovie } from "../../src/capture/mov.ts";
import { usedRows } from "../../src/capture/png.ts";
import type { RenderOptions } from "../../src/media/index.ts";
import { FleeceError } from "../../src/errors.ts";
import { createFleece } from "../../src/engine/engine.ts";
import { contactSheet, footageFrame, probe, renderVideo, runFfmpeg } from "../../src/media/index.ts";
import { buildGraph } from "../../src/media/graph.ts";
import { focusTrack, sample } from "../../src/media/motion.ts";
import type { FocusKey, ResolvedVideo } from "../../src/types.ts";
import { counter, ffmpeg, ffprobe, makeClip, makeVideo, readCounter, rgbFrame, scratchDir } from "./media-helpers.ts";

const dir = scratchDir("media-test");
const at = dir.path;
const quick: RenderOptions = { preset: "ultrafast", crf: 10, threads: 4 };
const small = { width: 540, height: 960, scale: 0.5 };
/** Where the footage is in a small "fit" picture, for reading the counter. */
const FIT_CROP = "crop=iw:100:0:430";
const range = (from: number, count: number, step = 1): number[] => Array.from({ length: count }, (_, i) => from + i * step);
const encode = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p"];

before(() => {
  ffmpeg("-f", "lavfi", "-i", `color=black:s=640x360:r=30:d=12,${counter}`, ...encode, "-g", "100", at("counter.mp4"));
  ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1", at("silence.wav"));
});
after(dir.remove);

async function render(video: ResolvedVideo, overlay?: string, options: RenderOptions = quick): Promise<string> {
  const out = at("out.mp4");
  await renderVideo(video, overlay, at("silence.wav"), out, options);
  return out;
}
const fit = (path: string, from: number, to: number, start = 0, extra = {}) => makeClip(path, from, to, start, { layout: "fit", ...extra });

test("clips start and end on the exact source frame, also when sped up", async () => {
  const src = at("counter.mp4");
  const out = await render(makeVideo([fit(src, 3, 4), fit(src, 7.5, 8.5, 1, { speed: 2 }), fit(src, 5.2, 5.4, 1.5)], small));
  assert.deepEqual(readCounter(out, FIT_CROP), [...range(90, 30), ...range(225, 15, 2), ...range(156, 6)]);
});

test("clips that follow each other in the source share a decoder and still show their own frames", async () => {
  const src = at("counter.mp4");
  const video = makeVideo([
    fit(src, 1, 1.5), fit(src, 1.5, 2, 0.5), fit(src, 3.1, 4.1, 1, { speed: 2 }), fit(src, 6.5, 7, 1.5), // one after the other
    fit(src, 6, 6.2, 2), // back again
    fit(src, 11, 11.2, 2.2), // far away
  ], small);
  assert.equal((await buildGraph(video, undefined, { first: 0, frames: video.frames }, 4)).count, 3);
  assert.deepEqual(readCounter(await render(video), FIT_CROP), [...range(30, 30), ...range(93, 15, 2), ...range(195, 15), ...range(180, 6), ...range(330, 6)]);
});

test("variable frame rate: a frame held for seconds is still there when a clip starts in the middle of it", async () => {
  // Frame 30 stays on screen from 1 s to 4 s, then the counter goes on.
  ffmpeg("-i", at("counter.mp4"), "-vf", "select='lte(n,30)+gte(n,120)'", "-fps_mode", "vfr", ...encode, at("vfr.mp4"));
  const out = await render(makeVideo([fit(at("vfr.mp4"), 3.5, 4.5)], small));
  assert.deepEqual(readCounter(out, FIT_CROP), [...Array(15).fill(30), ...range(120, 15)]);
});

test("a source whose timestamps start late, and one without an index, and one that ends before the clip does", async () => {
  ffmpeg("-i", at("counter.mp4"), "-c", "copy", "-output_ts_offset", "5", at("late.ts"));
  assert.ok(Number(ffprobe(at("late.ts"), "format=start_time").format.start_time) > 4);
  const late = readCounter(await render(makeVideo([fit(at("late.ts"), 2, 2.5)], small)), FIT_CROP);
  assert.deepEqual(late, range(60, 15));
  // What a browser's recorder writes: no duration and no index.
  ffmpeg("-i", at("counter.mp4"), "-c", "copy", "-f", "matroska", "-live", "1", at("recorded.webm"));
  assert.ok(Math.abs((await probe(at("recorded.webm"))).duration - 12) < 0.1);
  assert.deepEqual(readCounter(await render(makeVideo([fit(at("recorded.webm"), 4, 4.5)], small)), FIT_CROP), range(120, 15));
  const short = readCounter(await render(makeVideo([fit(at("counter.mp4"), 11.8, 12.4)], small)), FIT_CROP);
  assert.deepEqual(short, [...range(354, 6), ...Array(12).fill(359)]);
});

test("60 fps footage gives every other frame and an odd output rate keeps its frame count", async () => {
  ffmpeg("-f", "lavfi", "-i", `color=black:s=640x360:r=60:d=4,${counter}`, ...encode, at("sixty.mp4"));
  assert.deepEqual(readCounter(await render(makeVideo([fit(at("sixty.mp4"), 1, 2)], small)), FIT_CROP), range(60, 30, 2));
  const out = await render(makeVideo([fit(at("sixty.mp4"), 0, 2)], { ...small, fps: 23.976 }));
  assert.equal(Number(ffprobe(out, "stream=nb_read_frames").streams[0].nb_read_frames), 48);
});

test("the file is what upload pages expect", async () => {
  const out = await render(makeVideo([makeClip(at("counter.mp4"), 0, 1.5, 0)]), undefined, {});
  const { streams: [v, a], format } = ffprobe(out, "stream=codec_name,profile,width,height,pix_fmt,color_space,color_primaries,color_transfer,color_range,r_frame_rate,nb_read_frames,sample_rate,channels,duration,sample_aspect_ratio:format=duration");
  assert.deepEqual(
    [v.codec_name, v.profile, v.width, v.height, v.pix_fmt, v.r_frame_rate, v.nb_read_frames, v.sample_aspect_ratio],
    ["h264", "High", 1080, 1920, "yuv420p", "30/1", "45", "1:1"],
  );
  assert.deepEqual([v.color_space, v.color_primaries, v.color_transfer, v.color_range], ["bt709", "bt709", "bt709", "tv"]);
  assert.deepEqual([a.codec_name, a.sample_rate, a.channels], ["aac", "48000", 2]);
  assert.ok(Math.abs(Number(format.duration) - 1.5) < 0.03);
  const head = readFileSync(out);
  assert.ok(head.indexOf("moov") < head.indexOf("mdat"), "faststart");
});

test("the default encoder keeps detail and frame timing across hard cuts at upload quality", async () => {
  const src = at("detail.mp4");
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=3,negate=enable='between(n,31,62)'",
    ...encode, "-colorspace", "bt709", "-color_range", "tv", src);
  const out = await render(makeVideo([makeClip(src, 0, 3, 0)], small), undefined, { crf: 21 });
  const frames = ffprobe(out, "frame=media_type,key_frame,pict_type").frames
    .filter((frame: { media_type: string }) => frame.media_type === "video");
  assert.equal(frames.length, 90);
  assert.ok(frames[0].key_frame && frames.slice(1, 61).some((frame: { key_frame: number }) => frame.key_frame));
  assert.ok(frames.every((frame: { pict_type: string }) => ["I", "P"].includes(frame.pict_type)));
  const stats = ffmpeg("-i", src, "-i", out, "-filter_complex", "[0:v][1:v]ssim=stats_file=-", "-an", "-f", "null", "-").toString();
  const scores = Array.from(stats.matchAll(/All:([\d.]+)/g), (match) => Number(match[1]));
  assert.equal(scores.length, frames.length);
  assert.ok(Math.min(...scores) > 0.98, `lowest frame SSIM ${Math.min(...scores)}`);
});

test("an explicit preset and higher compression keep bidirectional prediction", async () => {
  for (const options of [{ preset: "superfast" }, { crf: 28 }] as const) {
    const out = await render(makeVideo([fit(at("counter.mp4"), 0, 1.5)], small), undefined, options);
    const frames = ffprobe(out, "frame=pict_type").frames;
    assert.ok(frames.some((frame: { pict_type: string }) => frame.pict_type === "B"));
    assert.deepEqual(readCounter(out, FIT_CROP), range(0, 45));
  }
});

test("rotated, anamorphic and odd-sized sources keep their shape", async () => {
  // A white square on black in each source must stay square.
  const square = (w: number, h: number, sar = 1) => `color=black:s=${w}x${h}:r=30:d=0.5,drawbox=x=${w / 2 - 60 / sar}:y=${h / 2 - 60}:w=${120 / sar}:h=120:t=fill:color=white,setsar=${sar}`;
  ffmpeg("-f", "lavfi", "-i", square(640, 360), ...encode, at("plain.mp4"));
  ffmpeg("-display_rotation", "90", "-i", at("plain.mp4"), "-c", "copy", at("turned.mp4"));
  ffmpeg("-f", "lavfi", "-i", square(480, 360, 4 / 3), ...encode, at("anamorphic.mp4"));
  ffmpeg("-f", "lavfi", "-i", square(641, 359), "-c:v", "ffv1", "-pix_fmt", "yuv444p", at("odd.mkv"));
  const turned = await probe(at("turned.mp4"));
  assert.deepEqual([turned.width, turned.height, turned.rotation], [360, 640, 90]);
  assert.equal((await probe(at("anamorphic.mp4"))).width, 640);
  for (const file of ["plain.mp4", "turned.mp4", "anamorphic.mp4", "odd.mkv"]) {
    for (const focus of [[{ t: 0, x: 0.5, y: 0.5 }], [{ t: 0, x: 0.5, y: 0.5, zoom: 1.0001 }, { t: 0.5, x: 0.5, y: 0.5, zoom: 1.0002, ease: "smooth" }]] as FocusKey[][]) {
      const rgb = rgbFrame(await render(makeVideo([makeClip(at(file), 0, 0.5, 0, { focus })], small)), 3);
      const white = (x: number, y: number) => rgb[(y * 540 + x) * 3]! > 128;
      const [w, h] = [range(0, 540).filter((x) => white(x, 480)).length, range(0, 960).filter((y) => white(270, y)).length];
      assert.ok(Math.abs(w - h) <= 3 && w > 100, `${file}: ${w} x ${h}`);
    }
  }
});

test("moving crops are smooth to a small fraction of a pixel", async () => {
  // A soft white dot; its centre of mass in the output is compared with where the camera path puts it.
  ffmpeg("-f", "lavfi", "-i", "color=black:s=1920x1080:r=30:d=1,format=gray,geq=lum='220*exp(-((X-960)^2+(Y-540)^2)/800)'", "-frames:v", "1", at("dot.png"));
  ffmpeg("-loop", "1", "-framerate", "30", "-t", "3", "-i", at("dot.png"), ...encode.slice(0, 4), "-crf", "4", "-pix_fmt", "yuv420p", at("dot.mp4"));
  const keys: FocusKey[] = [{ t: 0, x: 0.45, y: 0.5 }, { t: 3, x: 0.52, y: 0.5, zoom: 1.12, ease: "smooth" }];
  const out = await render(makeVideo([makeClip(at("dot.mp4"), 0, 3, 0, { focus: keys })]), undefined, { ...quick, crf: 4 });
  const raw = ffmpeg("-i", out, "-vf", "format=gray", "-f", "rawvideo", "-");
  const [cx, zoom] = [focusTrack(keys, 0, 30, (k) => k.x), focusTrack(keys, 0, 30, (k) => k.zoom ?? 1)];
  const errors = range(0, 90).map((f) => {
    let [sum, sx, sy] = [0, 0, 0];
    for (let y = 700; y < 1220; y++) for (let x = 0; x < 1080; x++) {
      const v = Math.max(0, raw[(f * 1920 + y) * 1080 + x]! - 24);
      sum += v; sx += v * (x + 0.5); sy += v * (y + 0.5);
    }
    const span = (1080 * 9) / 16 / sample(zoom, f);
    return [sx / sum - (((960.5 - sample(cx, f) * 1920) / span + 0.5) * 1080), sy / sum - (960 + (0.5 * 1080) / span)];
  });
  for (const axis of [0, 1]) {
    const list = errors.map((e) => e[axis]!);
    const mean = list.reduce((a, b) => a + b) / list.length;
    const jitter = Math.max(...list.map((e) => Math.abs(e - mean)));
    assert.ok(Math.abs(mean) < 0.3, `offset ${mean.toFixed(3)} px`);
    assert.ok(jitter < 0.1, `jitter ${jitter.toFixed(3)} px`);
  }
});

test("zooming a native-size SDR frame keeps motion smooth and midtones steady", async () => {
  const path = at("native.mp4");
  const { width, height } = small;
  ffmpeg("-f", "lavfi", "-i", `color=gray:s=${width}x${height}:r=30:d=2,geq=lum='110+100*exp(-((X-270)^2+(Y-480)^2)/360)':cb=128:cr=128`,
    ...encode, "-colorspace", "bt709", "-color_range", "tv", path);
  const keys: FocusKey[] = [{ t: 0, x: 0.5, y: 0.5 }, { t: 2, x: 0.54, y: 0.5, zoom: 1.16 }];
  const out = await render(makeVideo([makeClip(path, 0, 2, 0, { focus: keys })], small), undefined, { ...quick, crf: 4 });
  const raw = ffmpeg("-i", out, "-vf", "extractplanes=y", "-f", "rawvideo", "-");
  const cx = focusTrack(keys, 0, 30, (k) => k.x);
  const zoom = focusTrack(keys, 0, 30, (k) => k.zoom ?? 1);
  assert.equal(raw.length, 60 * width * height);
  for (let f = 0; f < 60; f++) {
    const start = f * height * width;
    assert.ok(Math.abs(raw[start + 100 * width + 100]! - 110) <= 1, `grey level on frame ${f}`);
    let weight = 0, sx = 0;
    for (let y = 400; y < 560; y++) for (let x = 160; x < 380; x++) {
      const v = Math.max(0, raw[start + y * width + x]! - 116);
      weight += v;
      sx += v * (x + 0.5);
    }
    const expected = width / 2 + (270.5 - sample(cx, f) * width) * sample(zoom, f);
    assert.ok(Math.abs(sx / weight - expected) < 0.1, `motion on frame ${f} off by ${sx / weight - expected} px`);
  }
});

test("a crop at the very edge of the source never shows black", async () => {
  ffmpeg("-f", "lavfi", "-i", "color=0xD0D0D0:s=640x360:r=30:d=1", ...encode, at("grey.mp4"));
  const focus: FocusKey[] = [{ t: 0, x: 0, y: 0 }, { t: 0.5, x: 1, y: 1, zoom: 1.1, ease: "smooth" }];
  const out = await render(makeVideo([makeClip(at("grey.mp4"), 0, 0.5, 0, { focus })], small));
  for (const f of [0, 7, 14]) {
    const rgb = rgbFrame(out, f);
    assert.ok(rgb.every((v) => v > 200), `frame ${f}`);
  }
});

test("single-resize and two-resize camera frames stay smooth and steady across zoom cuts", async () => {
  const path = at("rhythm-dot.mp4");
  const { width, height } = small;
  ffmpeg("-f", "lavfi", "-i", `color=gray:s=${width}x${height}:r=30:d=2,geq=lum='110+100*exp(-((X-270)^2+(Y-480)^2)/360)':cb=128:cr=128`,
    ...encode, "-colorspace", "bt709", "-color_range", "tv", path);
  // First second crosses near-1:1 (two-resize) into smooth zoom; second jumps to 1.35x creep (single-resize).
  const keys: FocusKey[] = [
    { t: 0, x: 0.5, y: 0.5, zoom: 1, ease: "cut" },
    { t: 0.967, x: 0.52, y: 0.49, zoom: 1.08, ease: "smooth" },
    { t: 1, x: 0.48, y: 0.51, zoom: 1.35, ease: "cut" },
    { t: 1.967, x: 0.51, y: 0.49, zoom: 1.42, ease: "smooth" },
  ];
  const out = await render(makeVideo([makeClip(path, 0, 2, 0, { focus: keys })], small), undefined, { ...quick, crf: 4 });
  const raw = ffmpeg("-i", out, "-vf", "extractplanes=y", "-f", "rawvideo", "-");
  const cx = focusTrack(keys, 0, 30, (k) => k.x);
  const cy = focusTrack(keys, 0, 30, (k) => k.y);
  const zoom = focusTrack(keys, 0, 30, (k) => k.zoom ?? 1);
  const clamp = (c: number, half: number) => Math.min(Math.max(c, half), Math.max(half, 1 - half));
  assert.equal(raw.length, 60 * width * height);
  for (let f = 0; f < 60; f++) {
    const start = f * height * width;
    assert.ok(Math.abs(raw[start + 80 * width + 80]! - 110) <= 1, `grey level on frame ${f}`);
    let weight = 0, sx = 0, sy = 0;
    for (let y = 320; y < 640; y++) for (let x = 120; x < 420; x++) {
      const v = Math.max(0, raw[start + y * width + x]! - 116);
      weight += v; sx += v * (x + 0.5); sy += v * (y + 0.5);
    }
    const z = sample(zoom, f);
    const expX = width / 2 + (270.5 - clamp(sample(cx, f), 0.5 / z) * width) * z;
    const expY = height / 2 + (480.5 - clamp(sample(cy, f), 0.5 / z) * height) * z;
    assert.ok(Math.abs(sx / weight - expX) < 0.1, `x motion on frame ${f} off by ${(sx / weight - expX).toFixed(4)} px`);
    assert.ok(Math.abs(sy / weight - expY) < 0.1, `y motion on frame ${f} off by ${(sy / weight - expY).toFixed(4)} px`);
  }
});

test("overlay colours come out exactly, over footage and only where the overlay is", async () => {
  const boxes = "color=black@0:s=540x960:r=30:d=0.5,format=rgba,drawbox=0:0:270:200:color=0xFF7A00:t=fill:replace=1,drawbox=270:0:270:200:color=white:t=fill:replace=1,drawbox=0:200:540:200:color=white@0.5:t=fill:replace=1";
  ffmpeg("-f", "lavfi", "-i", boxes, "-c:v", "png", "-pix_fmt", "rgba", at("overlay.mov"));
  ffmpeg("-f", "lavfi", "-i", "color=0x305080:s=640x360:r=30:d=1,scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,format=yuv420p,setparams=colorspace=bt709:range=tv", ...encode, at("blue.mp4"));
  const out = await render(makeVideo([makeClip(at("blue.mp4"), 0, 1, 0)], small), at("overlay.mov"));
  const [rgb, last, gone] = [rgbFrame(out, 5), rgbFrame(out, 14), rgbFrame(out, 15)];
  assert.ok(last[0]! > 250 && gone[0]! < 60, "the overlay is there up to its last frame");
  const near = (x: number, y: number, want: number[]) => {
    const got = [...rgb.subarray((y * 540 + x) * 3, (y * 540 + x) * 3 + 3)];
    assert.ok(got.every((v, i) => Math.abs(v - want[i]!) <= 3), `(${x},${y}) is ${got}, expected ${want}`);
  };
  near(100, 100, [255, 122, 0]);
  near(400, 100, [255, 255, 255]);
  near(270, 300, [0x97, 0xa7, 0xbf]);
  near(270, 700, [0x30, 0x50, 0x80]);
});

test("the export logo covers the graphics, cycles on the output clock and leaves the audio in place", async () => {
  const path = at("logo.png");
  ffmpeg("-f", "lavfi", "-i", "color=red@0.5:s=100x50,format=rgba", "-frames:v", "1", path);
  const overlay = at("white.mov");
  ffmpeg("-f", "lavfi", "-i", "color=white:s=540x960:r=30:d=2.2,format=rgba", "-c:v", "png", overlay);
  const video = makeVideo([makeClip(at("counter.mp4"), 0, 2.2, 0)], small);
  const logo = { path, x: 440, y: 50, cycle: { show: 1, hide: 1 } };
  const out = await render(video, overlay, { ...quick, logo });
  const { streams } = ffprobe(out, "stream=codec_type,nb_read_frames");
  assert.deepEqual(streams.map((s: { codec_type: string }) => s.codec_type), ["video", "audio"]);
  assert.equal(Number(streams[0].nb_read_frames), 66);
  for (const f of [0, 29, 30, 59, 60, 65]) {
    const rgb = rgbFrame(out, f);
    const i = (75 * 540 + 490) * 3;
    const visible = f < 30 || f >= 60;
    assert.ok(rgb[i]! > 246 && Math.abs(rgb[i + 1]! - (visible ? 128 : 255)) < 8, `frame ${f}`);
    assert.ok(rgb[i - 300 + 1]! > 246);
  }
  await assert.rejects(render(video, overlay, { ...quick, logo: { ...logo, x: 441 } }), /logo/i);
  await assert.rejects(render(video, overlay, { ...quick, logo: { ...logo, cycle: { show: 0, hide: 1 } } }), /logo/i);
});

test("an export logo follows the same root and overwrite checks as source footage", async () => {
  const other = scratchDir("other");
  const engine = await createFleece({ mediaRoots: [at(".")] });
  const project = { fleece: 1 as const, sources: { main: { path: at("counter.mp4") } }, clips: [{ from: 0, to: 1 }], captions: false as const };
  try {
    const logo = { path: other.path("outside.png"), x: 0, y: 0 };
    writeFileSync(logo.path, "outside");
    await assert.rejects(engine.render(project, at("final.mp4"), { logo }), /outside/i);
    const path = at("untouched.png");
    writeFileSync(path, "original");
    await assert.rejects(engine.render(project, path, { logo: { ...logo, path } }), /replace/i);
    assert.equal(readFileSync(path, "utf8"), "original");
  } finally {
    await engine.close();
    other.remove();
  }
});

test("thin coloured overlay edges keep full chroma saturation and untouched footage stays lossless", async () => {
  // A 1px bright yellow line on pure transparent over blue: naive 4:2:0 subsampling dilutes its chroma toward neutral grey (U~118),
  // whereas alpha-weighted 4:2:0 preserves the exact 50/50 blend (U~89). Also verify BT.709 limited-range white/black luma (235/16)
  // and exact 2x2 box isolation between adjacent contrasting strokes (rows 300..301 green vs row 302 pink).
  ffmpeg("-f", "lavfi", "-i",
    "color=black@0:s=540x960:r=30:d=0.2,format=rgba,"
    + "drawbox=20:160:200:40:color=white@1.0:t=fill:replace=1,"
    + "drawbox=260:160:200:40:color=black@1.0:t=fill:replace=1,"
    + "drawbox=20:271:500:1:color=0xFFE600@1.0:t=fill:replace=1,"
    + "drawbox=20:300:500:2:color=0x00FF80@0.3:t=fill:replace=1,"
    + "drawbox=20:302:500:1:color=0xFF00AA@0.7:t=fill:replace=1",
    "-c:v", "png", "-pix_fmt", "rgba", at("thin.mov"));
  ffmpeg("-f", "lavfi", "-i", "color=0x305080:s=540x960:r=30:d=0.2,scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,format=yuv420p,setparams=colorspace=bt709:range=tv", ...encode, at("solid-blue.mp4"));
  const video = makeVideo([makeClip(at("solid-blue.mp4"), 0, 0.2, 0)], small);
  const graph = await buildGraph(video, at("thin.mov"), { first: 0, frames: 2 }, 2);
  const raw = ffmpeg("-filter_complex_threads", "2", ...graph.inputs, "-filter_complex", graph.chains.join(";"), "-map", "[picture]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-");
  const w = 540, h = 960;
  const yAt = (x: number, y: number) => raw[y * w + x]!;
  const uAt = (cx: number, cy: number) => raw[w * h + cy * (w / 2) + cx]!;
  const vAt = (cx: number, cy: number) => raw[w * h + (w * h) / 4 + cy * (w / 2) + cx]!;
  // Pure white and black stay in BT.709 limited range (235 and 16, not full-range 255/0).
  assert.equal(yAt(100, 180), 235, `white Y=${yAt(100, 180)}, expected 235`);
  assert.equal(yAt(360, 180), 16, `black Y=${yAt(360, 180)}, expected 16`);
  // Row 271 (cy = 135) is 50% yellow (U~25, V~148) + 50% blue (U~153, V~113) -> U~89, V~130 (naive 4:2:0 gives U~118).
  assert.ok(Math.abs(uAt(100, 135) - 89) <= 2, `1px yellow line U=${uAt(100, 135)}, expected ~89`);
  assert.ok(Math.abs(vAt(100, 135) - 130) <= 2, `1px yellow line V=${vAt(100, 135)}, expected ~130`);
  // Row 302 (cy = 151) is 1px pink@0.7 adjacent to green@0.3 on rows 300..301: 2x2 box keeps pink chroma isolated (U~161, V~155; 4-tap bilinear bleeds to V~145).
  assert.ok(Math.abs(uAt(100, 151) - 161) <= 2, `adjacent 1px pink U=${uAt(100, 151)}, expected ~161`);
  assert.ok(Math.abs(vAt(100, 151) - 155) <= 2, `adjacent 1px pink V=${vAt(100, 151)}, expected ~155`);
  // Adjacent untouched row (cy = 134) keeps the exact source chroma with no ringing or shift.
  assert.equal(uAt(100, 134), uAt(100, 50));
  assert.equal(vAt(100, 134), vAt(100, 50));
});

test("a one-frame overlay appears exactly once even at the end of a hold", async () => {
  const video = makeVideo([fit(at("counter.mp4"), 0, 1)], small);
  const path = at("one-frame.mov");
  ffmpeg("-f", "lavfi", "-i", "color=white:s=540x960:r=30,format=rgba", "-frames:v", "1", "-c:v", "png", path);
  const first = await render(video, path);
  // White lights up all ten bits of the counter.
  assert.deepEqual(readCounter(first, FIT_CROP), [1023, ...range(1, 29)]);

  const held = await PngMovie.create(at("last-frame.mov"));
  const store = async (colour: string) => {
    const png = ffmpeg("-f", "lavfi", "-i", `color=${colour}:s=540x960,format=rgba`, "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-");
    return held.store(png, await usedRows(png));
  };
  const blank = await store("black@0"), white = await store("white");
  await held.finish([...Array(29).fill(blank), white], 540, 960, 30);
  const last = await render(video, at("last-frame.mov"));
  assert.deepEqual(readCounter(last, FIT_CROP), [...range(0, 29), 1023]);
});

test("dual-track coalesced active holds preserve exact switch and final-frame timing", async () => {
  const picture = (name: string, size: string, box: string): Buffer => {
    ffmpeg("-f", "lavfi", "-i", `color=black@0:s=${size},format=rgba${box}`, "-frames:v", "1", at(name));
    return readFileSync(at(name));
  };
  const movie = await PngMovie.create(at("dual-holds.mov"));
  const blank = await movie.store(picture("dh-blank.png", "540x960", ""), { top: 960, bottom: 0 });
  const topFull = await movie.store(picture("dh-top.png", "540x960", ",drawbox=0:120:540:80:color=0xFF7A00:t=fill:replace=1"), { top: 120, bottom: 200 });
  const strip = { top: 680, height: 160 };
  const capA = await movie.store(picture("dh-capa.png", "540x160", ",drawbox=0:40:540:80:color=0x00A0FF:t=fill:replace=1"), { top: 720, bottom: 800 });
  const capB = await movie.store(picture("dh-capb.png", "540x160", ",drawbox=0:40:540:80:color=0x00E060:t=fill:replace=1"), { top: 720, bottom: 800 });
  capA.narrow = true;
  capB.narrow = true;
  // 40f full-track hold (0..39), 49f strip-track hold (40..88), 1f final frame (89).
  await movie.finish(
    [...Array(40).fill(topFull), ...Array(49).fill(capA), capB],
    540, 960, 30,
    { strip, blank },
  );
  const out = await render(makeVideo([fit(at("counter.mp4"), 0, 3)], small), at("dual-holds.mov"));
  const seen = (frame: number) => {
    const rgb = rgbFrame(out, frame);
    const label = (y: number) => {
      const [r, g, b] = rgb.subarray((y * 540 + 270) * 3);
      return r! > 200 && b! < 60 ? "top" : b! > 200 && r! < 60 ? "capA" : g! > 190 && r! < 60 ? "capB" : "-";
    };
    return `${label(160)} ${label(760)}`;
  };
  assert.deepEqual([0, 39, 40, 88, 89].map(seen), ["top -", "top -", "- capA", "- capA", "- capB"]);
});

test("distant bands on one track are time-trimmed and cropped independently without leaking across gaps", async () => {
  const picture = (name: string, box: string): Buffer => {
    ffmpeg("-f", "lavfi", "-i", `color=black@0:s=540x960,format=rgba${box}`, "-frames:v", "1", at(name));
    return readFileSync(at(name));
  };
  const movie = await PngMovie.create(at("distant.mov"));
  const [blank, top, bottom] = await Promise.all([
    picture("d-blank.png", ""),
    picture("d-top.png", ",drawbox=0:120:540:80:color=0xFF7A00:t=fill:replace=1"),
    picture("d-bot.png", ",drawbox=0:720:540:80:color=0x00A0FF:t=fill:replace=1"),
  ].map(async (png) => movie.store(png, await usedRows(png))));
  // Band 0 at frames 0..30 (top), blank gap 30..60, band 1 at frames 60..90 (bottom).
  await movie.finish([...Array(30).fill(top), ...Array(30).fill(blank), ...Array(30).fill(bottom)], 540, 960, 30);
  const out = await render(makeVideo([fit(at("counter.mp4"), 0, 3)], small), at("distant.mov"));
  const seen = (frame: number) => {
    const rgb = rgbFrame(out, frame);
    return [160, 480, 760].map((y) => {
      const [r, , b] = rgb.subarray((y * 540 + 270) * 3);
      return r! > 200 && b! < 60 ? "top" : b! > 200 && r! < 60 ? "bot" : "-";
    }).join(" ");
  };
  assert.deepEqual([0, 29, 30, 59, 60, 89].map(seen), ["top - -", "top - -", "- - -", "- - -", "- - bot", "- - bot"]);
});

test("a captured overlay covers its frames and rows exactly, and the footage around it stays as it was", async () => {
  const picture = (name: string, box: string): Buffer => {
    ffmpeg("-f", "lavfi", "-i", `color=black@0:s=540x960,format=rgba${box}`, "-frames:v", "1", at(name));
    return readFileSync(at(name));
  };
  const movie = await PngMovie.create(at("captured.mov"));
  const [blank, low, high] = await Promise.all([picture("blank.png", ""), picture("low.png", ",drawbox=0:601:540:99:color=0xFF7A00:t=fill:replace=1"), picture("high.png", ",drawbox=0:101:540:599:color=0x00A0FF:t=fill:replace=1")]
    .map(async (png) => movie.store(png, await usedRows(png))));
  // Changes at frames 20, 60 and 81; the last picture stays to the end.
  await movie.finish([...Array(20).fill(blank), ...Array(40).fill(low), ...Array(21).fill(high), ...Array(39).fill(low)], 540, 960, 30);
  const video = makeVideo([fit(at("counter.mp4"), 0, 4)], small);
  const out = await render(video, at("captured.mov"));
  assert.deepEqual(readCounter(out, "crop=iw:60:0:380").slice(0, 60), range(0, 60));
  const colour = (rgb: Buffer, y: number): string => {
    const [r, , b] = rgb.subarray((y * 540 + 270) * 3);
    return r! > 200 && b! < 60 ? "low" : b! > 200 && r! < 60 ? "high" : "-";
  };
  const seen = (frame: number): string => { const rgb = rgbFrame(out, frame); return [99, 102, 599, 602, 698, 701].map((y) => colour(rgb, y)).join(" "); };
  const [none, lower, upper] = ["- - - - - -", "- - - low low -", "- high high high high -"];
  assert.deepEqual([0, 19, 20, 59, 60, 80, 81, 119].map(seen), [none, none, lower, lower, upper, upper, lower, lower]);
});

test("split shows the first focus above and the second below; fit puts the whole frame on a dark, blurred copy", async () => {
  ffmpeg("-f", "lavfi", "-i", "color=0xE02020:s=640x360:r=30:d=1,drawbox=320:0:320:360:color=0x2020E0:t=fill,scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,format=yuv420p,setparams=colorspace=bt709:range=tv", ...encode, at("halves.mp4"));
  const clips = [
    makeClip(at("halves.mp4"), 0, 0.5, 0, { layout: "split", focus: [{ t: 0, x: 0.2, y: 0.5 }], focus2: [{ t: 0, x: 0.8, y: 0.5 }] }),
    makeClip(at("halves.mp4"), 0, 0.5, 0.5, { layout: "fit" }),
  ];
  const out = await render(makeVideo(clips, small));
  const pixel = (rgb: Buffer, x: number, y: number) => [...rgb.subarray((y * 540 + x) * 3, (y * 540 + x) * 3 + 3)] as [number, number, number];
  const split = rgbFrame(out, 5), whole = rgbFrame(out, 20);
  assert.ok(pixel(split, 270, 470)[0] > 200 && pixel(split, 270, 490)[2] > 200, "the halves meet in the middle");
  assert.ok(pixel(whole, 60, 480)[0] > 200 && pixel(whole, 480, 480)[2] > 200);
  const back = pixel(whole, 60, 60);
  assert.ok(back[0] > 40 && back[0] < 130, `background ${back}`);
});

test("B-roll sits in its box for exactly its time: a picture with holes, and a video that ends early", async () => {
  ffmpeg("-f", "lavfi", "-i", "color=black@0:s=400x400,format=rgba,drawbox=100:100:200:200:color=0x00FF00:t=fill:replace=1", "-frames:v", "1", at("icon.png"));
  ffmpeg("-f", "lavfi", "-i", "color=0x0000FF:s=320x180:r=25:d=0.4", ...encode, at("blue-short.mp4"));
  const media: ResolvedVideo["media"] = [
    { id: "icon", path: at("icon.png"), kind: "image", start: 0.5, end: 1, box: { x: 0, y: 0, w: 400, h: 400 }, from: 0, fit: "cover", push: 0.05, at: { x: 0.5, y: 0.5 }, enter: "cut" },
    { id: "short", path: at("blue-short.mp4"), kind: "video", start: 0.5, end: 1.5, box: { x: 0, y: 960, w: 1080, h: 960 }, from: 0.2, fit: "cover", push: 0, at: { x: 0.5, y: 0.5 }, enter: "cut" },
  ];
  const out = await render(makeVideo([makeClip(at("grey.mp4"), 0, 1, 0), makeClip(at("grey.mp4"), 0, 1, 1)], { ...small, media }));
  const pixel = (frame: number, x: number, y: number) => [...rgbFrame(out, frame).subarray((y * 540 + x) * 3, (y * 540 + x) * 3 + 3)];
  assert.ok(pixel(14, 100, 100)[0]! > 180);
  assert.ok(pixel(15, 100, 100)[0]! < 60 && pixel(15, 10, 10)[0]! > 180, "transparent parts show the footage");
  assert.ok(pixel(29, 100, 100)[0]! < 60 && pixel(30, 100, 100)[0]! > 180);
  assert.ok(pixel(44, 270, 700)[2]! > 200 && pixel(44, 270, 700)[0]! < 60, "the last frame is held");
  assert.ok(pixel(45, 270, 700)[0]! > 180);
});

test("HDR footage becomes normal SDR: paper white is bright, highlights are not cut off", async () => {
  // 10-bit PQ patches for 1, 100, 203 and 1000 nits.
  const patches = [195, 509, 573, 723].map((y, i) => `if(between(X,${i * 160},${i * 160 + 159}),${y},`).join("");
  ffmpeg("-f", "lavfi", "-i", `color=black:s=640x360:r=30:d=0.5,format=yuv420p10le,geq=lum='${patches}64))))':cb=512:cr=512,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv`,
    ...encode.slice(0, 6), "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc", at("hdr.mp4"));
  assert.equal((await probe(at("hdr.mp4"))).hdr, true);
  const rgb = rgbFrame(await render(makeVideo([fit(at("hdr.mp4"), 0, 0.5)], small)), 3);
  const [dark, mid, paper, bright] = range(0, 4).map((i) => rgb[(480 * 540 + 67 + i * 135) * 3]!) as [number, number, number, number];
  assert.ok(dark < 40 && mid > 160 && mid < 205 && paper > 220 && paper < 245 && bright > paper + 5, `${[dark, mid, paper, bright]}`);
});

test("forty clips that each follow sixty keys, with punches, render to the exact length", async () => {
  const clips = range(0, 40).map((i) => makeClip(at("counter.mp4"), (i * 1.7) % 11, ((i * 1.7) % 11) + 0.2, i * 0.2, {
    focus: range(0, 60).map((k) => ({ t: i * 0.2 + k / 300, x: 0.3 + ((i + k * 3) % 10) / 25, y: 0.5, zoom: 1 + (k % 3) / 10, ease: "smooth" as const })),
  }));
  const out = await render(makeVideo(clips, { ...small, punches: range(0, 20).map((i) => ({ at: i * 0.4, amount: 0.08, hold: 0.1 })) }));
  assert.equal(Number(ffprobe(out, "stream=nb_read_frames").streams[0].nb_read_frames), 240);
});

test("a preview frame looks like the same frame of the video", async () => {
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4", ...encode, at("pattern.mp4"));
  const src = at("pattern.mp4");
  const clips = [
    makeClip(src, 0.5, 1.5, 0, { focus: [{ t: 0, x: 0.3, y: 0.5 }, { t: 0.9, x: 0.6, y: 0.5, zoom: 1.3, ease: "smooth" }] }),
    makeClip(src, 1, 3, 1, { speed: 2, layout: "split", focus: [{ t: 1, x: 0.2, y: 0.4, zoom: 1.4 }] }),
    makeClip(src, 2, 3, 2, { layout: "fit" }),
  ];
  const media: ResolvedVideo["media"] = [{ id: "m", path: at("icon.png"), kind: "image", start: 2.2, end: 3, box: { x: 100, y: 100, w: 500, h: 500 }, from: 0, fit: "contain", push: 0.1, at: { x: 0.5, y: 0.5 }, enter: "cut" }];
  const video = makeVideo(clips, { ...small, punches: [{ at: 1.5, amount: 0.1, hold: 0.1 }], media });
  const out = await render(video);
  for (const frame of [0, 14, 29, 30, 46, 59, 60, 80]) {
    await footageFrame(video, frame / 30, at("frame.png"));
    const [a, b] = [ffmpeg("-i", at("frame.png"), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"), rgbFrame(out, frame)];
    let error = 0;
    for (let i = 0; i < a.length; i++) error += Math.abs(a[i]! - b[i]!);
    assert.ok(error / a.length < 2.5, `frame ${frame}: mean difference ${(error / a.length).toFixed(2)}`);
  }
});

test("a contact sheet takes any label and any mix of sizes", async () => {
  await contactSheet(range(0, 9).map((i) => ({ path: i % 2 ? at("icon.png") : at("dot.png"), label: `${i}s: it's 100% [a];b\\n "c", 🧠` })), at("sheet.jpg"));
  const [v] = ffprobe(at("sheet.jpg"), "stream=width,height").streams;
  assert.deepEqual([v.width, v.height], [276 * 4, 514 * 3]);
  await contactSheet(range(0, 4).map(() => ({ path: at("dot.png"), label: "wide" })), at("wide.jpg"), { width: 1920, height: 1080 });
  const [wide] = ffprobe(at("wide.jpg"), "stream=width,height").streams;
  assert.deepEqual([wide.width, wide.height], [486 * 2, 304 * 2]);
  await contactSheet([{ path: at("dot.png"), label: "" }], at("one.png"));
  assert.ok(existsSync(at("one.png")));
});

const problemOf = async (work: Promise<unknown>) => {
  const error = await work.then(() => assert.fail("should have failed"), (e: unknown) => e);
  assert.ok(error instanceof FleeceError, String(error));
  return error.problems[0]!;
};

test("bad files are named and explained", async () => {
  writeFileSync(at("broken.mp4"), "not a video");
  writeFileSync(at("sneaky.mp4"), "#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nfile:///etc/hostname\n#EXT-X-ENDLIST\n");
  assert.equal((await problemOf(probe(at("missing.mp4")))).code, "media-not-found");
  const broken = await problemOf(probe(at("broken.mp4")));
  assert.deepEqual([broken.code, broken.where], ["media-unreadable", at("broken.mp4")]);
  assert.match((await problemOf(probe(at("sneaky.mp4")))).code, /media-not-allowed|media-unreadable/);
  assert.equal((await problemOf(render(makeVideo([makeClip(at("silence.wav"), 0, 1, 0)])))).code, "media-no-picture");
  assert.match((await problemOf(runFfmpeg(["-i", "https://example.com/a.mp4", "-f", "null", "-"]))).message, /whitelist/i);
});

test("file names FFmpeg would read as something else work", async () => {
  const name = at("-100% 'x', [y];z:.png");
  copyFileSync(at("dot.png"), name);
  assert.equal((await probe(name)).width, 1920);
  const media: ResolvedVideo["media"] = [{ id: "m", path: name, kind: "image", start: 0, end: 0.2, box: { x: 0, y: 0, w: 400, h: 400 }, from: 0, fit: "cover", push: 0, at: { x: 0.5, y: 0.5 }, enter: "cut" }];
  await render(makeVideo([makeClip(at("grey.mp4"), 0, 0.2, 0)], { ...small, media }));
});

test("abort and timeout stop FFmpeg", async () => {
  const forever = ["-re", "-f", "lavfi", "-i", "color=black", "-f", "null", "-"];
  const abort = new AbortController();
  setTimeout(() => abort.abort(new Error("changed my mind")), 200);
  await assert.rejects(runFfmpeg(forever, { signal: abort.signal }), /changed my mind/);
  await assert.rejects(runFfmpeg(forever, { signal: abort.signal }), /changed my mind/);
  assert.equal((await problemOf(runFfmpeg(forever, { timeoutMs: 200 }))).code, "ffmpeg-timeout");
  const stopped = renderVideo(makeVideo([makeClip(at("counter.mp4"), 0, 12, 0)]), undefined, at("silence.wav"), at("stopped.mp4"), { signal: AbortSignal.timeout(400) });
  await assert.rejects(stopped);
  assert.ok(!existsSync(at("stopped.mp4")) && !existsSync(at("stopped.mp4.part")), "no half video is left");
});

test("overlay and b-roll stay on their frame, however the clips before them were rounded", async () => {
  const src = at("counter.mp4");
  // Lengths that are no whole number of microseconds: their rounding errors add up at every cut.
  const lengths = [19, 41, 7, 23, 11, 31, 13, 35];
  let frame = 0;
  const clips = lengths.map((n) => fit(src, frame / 30, (frame + n) / 30, (frame += n, frame - n) / 30));
  const count = (extra: string, path: string): Buffer => ffmpeg("-f", "lavfi", "-i", `color=black:s=540x960:r=30:d=6,${counter}${extra}`, "-frames:v", String(frame), "-c:v", "png", path);
  // The overlay counts in the upper part, b-roll in the lower one, the footage in the middle.
  count(",format=rgba,crop=540:200:0:0,pad=540:960:0:0:color=black@0", at("overlay.mov"));
  count("", at("broll.mov"));
  const media: ResolvedVideo["media"] = [{ id: "b", path: at("broll.mov"), kind: "video", start: 7 / 30, end: frame / 30, box: { x: 0, y: 1400, w: 1080, h: 400 }, from: 0, fit: "cover", push: 0, at: { x: 0.5, y: 0.5 }, enter: "cut" }];
  const out = await render(makeVideo(clips, { ...small, media }), at("overlay.mov"));
  assert.deepEqual(readCounter(out, FIT_CROP), range(0, frame));
  assert.deepEqual(readCounter(out, "crop=iw:100:0:50"), range(0, frame));
  assert.deepEqual(readCounter(out, "crop=iw:100:0:750").slice(7), range(0, frame - 7));
});
