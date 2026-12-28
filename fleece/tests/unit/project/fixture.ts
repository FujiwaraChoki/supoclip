import assert from "node:assert/strict";
import { parseTemplate, type Library } from "../../../src/template/index.ts";
import type { FaceSample, ProbeInfo, Project, Template, Word } from "../../../src/types.ts";

/** "one two three" becomes words of 0.4 s every 0.5 s, starting at `from`. */
export const speak = (text: string, from = 0, every = 0.5): Word[] =>
  text.split(" ").map((word, i) => ({ text: word, start: from + i * every, end: from + i * every + every * 0.8 }));

export const probe = (duration = 60, width = 1920, height = 1080): ProbeInfo =>
  ({ duration, width, height, fps: 30, hasAudio: true, hasVideo: true, hdr: false, rotation: 0, still: false });

const TEXT = "there are nine numbers here and one of them is half a million people and that is a lot more than ten thousand so think about it";
export const project = (extra: Partial<Project> = {}): Project => ({
  fleece: 1,
  sources: { main: { path: "/footage/talk.mp4", words: speak(TEXT) } },
  clips: [{ from: 0, to: 12 }],
  ...extra,
});
export const probes = { "/footage/talk.mp4": probe() };

/** A face of the usual size at a place of the source, five times a second. */
export const faces = (from: number, to: number, at: (t: number) => { x: number; y?: number; size?: number }[]): FaceSample[] =>
  Array.from({ length: Math.round((to - from) * 5) }, (_, i) => from + i / 5)
    .map((t) => ({ t, faces: at(t).map(({ x, y = 0.4, size = 0.12 }) => ({ x: x - size / 2, y: y - size * 0.89, w: size, h: size * 1.78 })) }));

const FILES = [
  `<template-info name="stat" version="1" kind="scene" min="1.2s" max="6s" regions="top center bottom" use="One number."></template-info>
<prop name="value" type="text" max="12" required fact lands>The number.</prop>
<prop name="label" type="text" max="24" fact>What it is.</prop>
<example duration="3">{ "props": { "value": "$10" }, "at": { "value": 0.6 } }</example>
<scene><div class="loud" in="slam" at="@value" sfx="impact">{{value}}</div><div if="label" in="rise" at="@value +0.3s">{{label}}</div></scene>`,
  `<template-info name="steps" version="1" kind="scene" min="1.5s" max="8s" regions="top bottom" use="Steps."></template-info>
<prop name="title" type="text" max="24">Headline.</prop>
<prop name="rows" type="list" min="2" max="4" required lands>Steps.<prop name="label" type="text" max="18" required>Words.</prop><prop name="weight" type="number">Size.</prop></prop>
<example duration="3">{ "props": { "rows": [{ "label": "A" }, { "label": "B" }] }, "at": { "rows.0": 0.5, "rows.1": 1 } }</example>
<scene><p if="title">{{title}}</p><p each="rows" in="pop" at="@item">{{item.label}}</p></scene>`,
  `<template-info name="quote" version="1" kind="scene" verbatim min="1s" max="6s" regions="top center bottom" use="Words as said."></template-info>
<prop name="text" type="text" max="60" required>The words.</prop>
<example duration="2">{ "props": { "text": "so it goes" } }</example>
<scene><p in="rise" at="0s">{{text}}</p></scene>`,
  `<template-info name="caption-pop" version="1" kind="caption" min="0.1s" max="10s" regions="top center bottom" use="Captions."></template-info>
<prop name="words" type="list" min="1" max="8" required lands>Words.<prop name="text" type="text" max="60" required>Word.</prop><prop name="key" type="boolean">Colour it.</prop></prop>
<example duration="1">{ "props": { "words": [{ "text": "nobody" }, { "text": "knows" }, { "text": "why" }] }, "at": { "words.0": 0 } }</example>
<scene><span each="words" in="pop" at="@item" class-accent="item.key">{{item.text}}</span></scene>`,
];

export function library(...more: string[]): Library {
  const templates = [...FILES, ...more].map((source): Template => {
    const { template, problems } = parseTemplate(source);
    assert.ok(template, JSON.stringify(problems));
    return template;
  });
  return { get: (id) => templates.find((t) => t.id === id), list: (kind) => templates.filter((t) => !kind || t.kind === kind), all: () => templates };
}

export const near = (actual: number | undefined, expected: number, within = 0.02): void =>
  assert.ok(actual !== undefined && Math.abs(actual - expected) <= within, `${actual} is not ${expected}`);
