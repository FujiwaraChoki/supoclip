import assert from "node:assert/strict";
import type { Problem } from "../../../src/errors.ts";
import type { ExpandedScene, Template } from "../../../src/types.ts";
import { type ExpandInput, expandTemplate, parseTemplate } from "../../../src/template/index.ts";

export interface Parts {
  props?: string;
  style?: string;
  scene?: string;
  /** JSON of the example, without the outer braces around props. */
  example?: string;
  info?: string;
}

export const source = ({ props = "", style = "", scene = "<div>x</div>", example = "{}", info = "" }: Parts): string =>
  `<template-info name="demo" version="1" use="A test." ${info}></template-info>\n${props}\n<example>{ "props": ${example} }</example>\n<style>${style}</style>\n<scene>${scene}</scene>\n`;

export const problemsOf = (parts: Parts): Problem[] => parseTemplate(source(parts), "t.html").problems;

export const codes = (problems: Problem[]): string[] => problems.map((p) => p.code);

export function template(parts: Parts): Template {
  const { template: t, problems } = parseTemplate(source(parts), "t.html");
  assert.ok(t, JSON.stringify(problems, null, 2));
  return t;
}

export function expand(t: Template, props: Record<string, unknown> = {}, anchors: Record<string, number> = {}, more: Partial<ExpandInput> = {}): ExpandedScene & { problems: Problem[] } {
  const { expanded, problems } = expandTemplate(t, { props, anchors, duration: 3, where: "scenes.a", scene: "a", ...more });
  assert.ok(expanded, JSON.stringify(problems, null, 2));
  return { ...expanded, problems };
}

export const refuse = (t: Template, props: Record<string, unknown>, anchors: Record<string, number> = {}, more: Partial<ExpandInput> = {}): Problem[] => {
  const { expanded, problems } = expandTemplate(t, { props, anchors, duration: 3, where: "scenes.a", scene: "a", ...more });
  assert.equal(expanded, undefined, "expected an error");
  return problems;
};
