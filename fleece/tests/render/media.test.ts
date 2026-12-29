import assert from "node:assert/strict";
import { copyFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { crc32, deflateSync } from "node:zlib";
import { PngMovie } from "../../src/capture/mov.ts";
import { blankPng, usedRows } from "../../src/capture/png.ts";
import type { RenderOptions } from "../../src/media/index.ts";
import { FleeceError } from "../../src/errors.ts";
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

test("a crop at the very edge of the source never shows black", async () => {
  ffmpeg("-f", "lavfi", "-i", "color=0xD0D0D0:s=640x360:r=30:d=1", ...encode, at("grey.mp4"));
  const focus: FocusKey[] = [{ t: 0, x: 0, y: 0 }, { t: 0.5, x: 1, y: 1, zoom: 1.1, ease: "smooth" }];
  const out = await render(makeVideo([makeClip(at("grey.mp4"), 0, 0.5, 0, { focus })], small));
  for (const f of [0, 7, 14]) {
    const rgb = rgbFrame(out, f);
    assert.ok(rgb.every((v) => v > 200), `frame ${f}`);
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

test("overlay QTRLE round-trips exact RGBA pixels through FFmpeg across all PNG filters, repeated frames, transparent rows and mixed tracks", async () => {
  const [W, H, stripTop, stripH, fps] = [130, 80, 40, 36, 30];
  const encodePng = (rgba: Buffer, width: number, height: number, filterForRow: (y: number) => number): Buffer => {
    const stride = width * 4;
    const raw = Buffer.alloc(height * (stride + 1));
    const paeth = (a: number, b: number, c: number): number => {
      const p = a + b - c;
      const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
    };
    for (let y = 0; y < height; y++) {
      const f = filterForRow(y);
      const off = y * (stride + 1);
      raw[off] = f;
      for (let i = 0; i < stride; i++) {
        const cur = rgba[y * stride + i]!;
        const a = i >= 4 ? rgba[y * stride + i - 4]! : 0;
        const b = y > 0 ? rgba[(y - 1) * stride + i]! : 0;
        const c = y > 0 && i >= 4 ? rgba[(y - 1) * stride + i - 4]! : 0;
        const pred = f === 0 ? 0 : f === 1 ? a : f === 2 ? b : f === 3 ? (a + b) >>> 1 : paeth(a, b, c);
        raw[off + 1 + i] = (cur - pred) & 0xff;
      }
    }
    const chunk = (type: string, data: Buffer): Buffer => {
      const out = Buffer.concat([Buffer.alloc(4), Buffer.from(type, "latin1"), data, Buffer.alloc(4)]);
      out.writeUInt32BE(data.length, 0);
      out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4);
      return out;
    };
    return Buffer.concat([blankPng(width, height).subarray(0, 33), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
  };

  // Build full-height frames (each with >32 leading transparent rows, transparent margins, runs >127, literals, alpha and repeated rows).
  const makeFull = (seed: number): Buffer => {
    const rgba = Buffer.alloc(W * H * 4);
    for (let x = 0; x < W; x++) {
      // Row 36: transparent edges + 2-pixel runs + alternating literals + semi-transparent alpha
      const o36 = (36 * W + x) * 4;
      if (x >= 5 && x < W - 5) {
        const v = x < 15 ? 40 + seed * 17 : ((x * 29 + seed * 53) & 0xff);
        rgba[o36] = v; rgba[o36 + 1] = (v ^ 0x5a) & 0xff; rgba[o36 + 2] = (v * 3 + seed) & 0xff; rgba[o36 + 3] = x % 4 === 0 ? 128 : 255;
      }
      // Row 37: exact repeat of row 36 (tests Up-filter repeated-row RLE copy)
      rgba.copy(rgba, 37 * W * 4, 36 * W * 4, 37 * W * 4);
      // Row 38: full-width solid fill (>127 pixels to test run splitting)
      const o38 = (38 * W + x) * 4;
      rgba[o38] = (20 + seed * 31) & 0xff; rgba[o38 + 1] = 180; rgba[o38 + 2] = 90; rgba[o38 + 3] = 200;
    }
    return rgba;
  };
  const makeStrip = (seed: number): Buffer => {
    const rgba = Buffer.alloc(W * stripH * 4);
    for (let y = 8; y < 14; y++) {
      for (let x = 10; x < W - 10; x++) {
        const o = (y * W + x) * 4;
        rgba[o] = (x * 7 + seed * 41) & 0xff;
        rgba[o + 1] = (y * 19 + seed * 13) & 0xff;
        rgba[o + 2] = 240;
        rgba[o + 3] = y === 10 ? 64 : 255;
      }
    }
    return rgba;
  };

  const movie = await PngMovie.create(at("roundtrip-mixed.mov"));
  const fullBlankRgba = Buffer.alloc(W * H * 4);
  const stripBlankRgba = Buffer.alloc(W * stripH * 4);
  const blank = await movie.store(blankPng(W, H), { top: H, bottom: 0 });
  const blankDupPng = encodePng(fullBlankRgba, W, H, () => 2);
  const blankDup = await movie.store(blankDupPng, await usedRows(blankDupPng));
  assert.equal(blankDup.offset, blank.offset, "duplicate blank frame shares storage");

  const fullExpected: Buffer[] = [];
  const fullStored: (typeof blank)[] = [];
  for (let filter = 0; filter <= 4; filter++) {
    const rgba = makeFull(filter + 1);
    const encoded = encodePng(rgba, W, H, (y) => (y < 36 ? 2 : filter));
    const rows = await usedRows(encoded);
    assert.deepEqual(rows, { top: 36, bottom: 39 }, `full filter=${filter}`);
    fullExpected.push(rgba);
    fullStored.push(await movie.store(encoded, rows));
  }

  const stripExpected: Buffer[] = [];
  const stripStored: (typeof blank)[] = [];
  for (const [i, filter] of [2, 4].entries()) {
    const rgba = makeStrip(i + 1);
    const encoded = encodePng(rgba, W, stripH, () => filter);
    const rows = await usedRows(encoded);
    assert.deepEqual(rows, { top: 8, bottom: 14 }, `strip filter=${filter}`);
    const stored = await movie.store(encoded, { top: rows.top + stripTop, bottom: rows.bottom + stripTop });
    stored.narrow = true;
    stripExpected.push(rgba);
    stripStored.push(stored);
  }

  // Timeline with repeated blanks, all 5 full filters (each repeated), mixed narrow strips with blank gap, and trailing repeat.
  const entries: { stored: typeof blank; full: Buffer; strip: Buffer }[] = [
    ...Array.from({ length: 4 }, () => ({ stored: blank, full: fullBlankRgba, strip: stripBlankRgba })),
    ...Array.from({ length: 3 }, () => ({ stored: blankDup, full: fullBlankRgba, strip: stripBlankRgba })),
    ...fullStored.flatMap((s, i) => Array.from({ length: 3 }, () => ({ stored: s, full: fullExpected[i]!, strip: stripBlankRgba }))),
    ...Array.from({ length: 4 }, () => ({ stored: stripStored[0]!, full: fullBlankRgba, strip: stripExpected[0]! })),
    ...Array.from({ length: 3 }, () => ({ stored: blank, full: fullBlankRgba, strip: stripBlankRgba })),
    ...Array.from({ length: 4 }, () => ({ stored: stripStored[1]!, full: fullBlankRgba, strip: stripExpected[1]! })),
    ...Array.from({ length: 3 }, () => ({ stored: fullStored[4]!, full: fullExpected[4]!, strip: stripBlankRgba })),
  ];
  await movie.finish(entries.map((e) => e.stored), W, H, fps, { strip: { top: stripTop, height: stripH }, blank });

  const { streams } = ffprobe(at("roundtrip-mixed.mov"), "stream=codec_name,pix_fmt,width,height");
  assert.deepEqual(streams, [
    { codec_name: "qtrle", pix_fmt: "argb", width: W, height: H },
    { codec_name: "qtrle", pix_fmt: "argb", width: W, height: stripH },
  ]);

  const decodeTrack = (track: number): Buffer =>
    ffmpeg("-i", at("roundtrip-mixed.mov"), "-map", `0:v:${track}`, "-vf", `fps=${fps}:start_time=0`, "-pix_fmt", "rgba", "-f", "rawvideo", "-");
  const fullRaw = decodeTrack(0);
  const stripRaw = decodeTrack(1);
  assert.equal(fullRaw.length, entries.length * W * H * 4);
  assert.equal(stripRaw.length, entries.length * W * stripH * 4);
  entries.forEach((e, f) => {
    const fBytes = W * H * 4;
    const sBytes = W * stripH * 4;
    assert.equal(fullRaw.compare(e.full, 0, fBytes, f * fBytes, (f + 1) * fBytes), 0, `track 0 frame ${f} exact RGBA`);
    assert.equal(stripRaw.compare(e.strip, 0, sBytes, f * sBytes, (f + 1) * sBytes), 0, `track 1 frame ${f} exact RGBA`);
  });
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
