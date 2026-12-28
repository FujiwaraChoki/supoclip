import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { anthropicModel, chatModel, commandModel } from "../../../src/director/models.ts";
import { FleeceError } from "../../../src/errors.ts";
import type { ModelRequest } from "../../../src/types.ts";

const request: ModelRequest = { step: "plan", system: "Direct.", text: "Words", schema: { type: "object" } };
const reply = (body: object, status = 200, headers = {}) => new Response(JSON.stringify(body), { status, headers });
const done = { stop_reason: "end_turn", content: [{ type: "thinking", thinking: "" }, { type: "text", text: '{"ok":true}' }], usage: { input_tokens: 10, cache_read_input_tokens: 5, output_tokens: 7 } };

/** Answers with the given responses in turn. */
function claude(...responses: (Response | Error)[]) {
  const sent: { url: string; init: RequestInit; body: Record<string, any> }[] = [];
  const model = anthropicModel({ apiKey: "test-key", model: "claude-opus-5-6", fetch: async (url, init) => {
    sent.push({ url, init, body: JSON.parse(String(init.body)) });
    const next = responses[sent.length - 1];
    if (!next || next instanceof Error) throw next ?? new Error("unexpected call");
    return next;
  } });
  return { model, sent };
}
const problem = async (promise: Promise<unknown>) => { try { await promise; return "none"; } catch (e) { return e instanceof FleeceError ? e.message : `other: ${e}`; } };

test("Claude: request shape, images first, usage with cached input", async () => {
  const dir = await mkdtemp(join(tmpdir(), "fleece-models-"));
  await writeFile(join(dir, "sheet.jpg"), "picture");
  const { model, sent } = claude(reply(done));
  assert.deepEqual(await model({ ...request, images: [{ path: join(dir, "sheet.jpg"), mediaType: "image/jpeg" }] }), { json: { ok: true }, usage: { inputTokens: 15, outputTokens: 7 } });
  await rm(dir, { recursive: true });
  const { url, init, body } = sent[0]!;
  assert.equal(url, "https://api.anthropic.com/v1/messages");
  assert.equal((init.headers as Record<string, string>)["x-api-key"], "test-key");
  assert.equal((init.headers as Record<string, string>)["anthropic-version"], "2026-10-21");
  assert.deepEqual(body.output_config, { format: { type: "json_schema", schema: { type: "object" } } });
  assert.deepEqual(body.messages[0].content.map((c: { type: string }) => c.type), ["image", "text"]);
  assert.equal(body.messages[0].content[0].source.data, Buffer.from("picture").toString("base64"));
  assert.ok(!("temperature" in body), "this API version rejects sampling settings");
});

test("Claude: busy and schema failures are tried again, refusals and bad requests are not", async () => {
  const busy = claude(reply({}, 429, { "retry-after": "0.01" }), reply({ stop_reason: "schema_enforcement_failed", usage: { input_tokens: 3 } }), reply(done));
  assert.deepEqual((await busy.model(request)).usage, { inputTokens: 18, outputTokens: 7 });
  const refused = claude(reply({ stop_reason: "refusal", content: [] }), reply(done));
  assert.match(await problem(refused.model(request)), /model-failed.*refusal/);
  assert.equal(refused.sent.length, 1);
  const bad = claude(reply({ error: { type: "invalid_request_error", message: "schema is too large" } }, 400), reply(done));
  assert.match(await problem(bad.model(request)), /400: schema is too large/);
  assert.equal(bad.sent.length, 1);
});

const node = (script: string) => commandModel(process.execPath, ["-e", script]);

test("a command reads the request on stdin and prints the answer", async () => {
  const echo = "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const r=JSON.parse(s);console.log(JSON.stringify(";
  assert.deepEqual(await node(`${echo}{json:{step:r.step},usage:{inputTokens:1,outputTokens:2}}))})`)(request), { json: { step: "plan" }, usage: { inputTokens: 1, outputTokens: 2 } });
  assert.deepEqual(await node(`${echo}{scenes:[]}))})`)(request), { json: { scenes: [] } });
});

test("a command that fails says why", async () => {
  assert.match(await problem(node("console.error('no key');process.exit(3)")(request)), /code 3: no key/);
  assert.match(await problem(node("console.log('Sure! Here is')")(request)), /not JSON: "Sure! Here is"/);
  assert.match(await problem(commandModel("/no/such/program")(request)), /could not be started/);
});

test("stopping ends a call and the wait between two attempts", async () => {
  const stop = new AbortController();
  const { model, sent } = claude(reply({}, 429, { "retry-after": "60" }), reply(done));
  const waiting = model(request, stop.signal);
  setTimeout(() => stop.abort(new Error("enough")), 50);
  await assert.rejects(waiting, /enough|abort/i);
  assert.equal(sent.length, 1);
  assert.match(await problem(node("setInterval(() => {}, 1000)")(request, AbortSignal.timeout(300))), /model-failed/);
});

test("the way out of a refusal is not a new API key", async () => {
  const fix = (body: object) => claude(reply({ content: [], ...body })).model(request).then(() => "", (e) => (e as FleeceError).problems[0]!.fix);
  assert.match(await fix({ stop_reason: "refusal" }), /another model/);
  assert.match(await fix({ stop_reason: "max_tokens" }), /shorter/);
});

test("a command that prints without end is stopped", async () => {
  assert.match(await problem(node("const s='x'.repeat(1e6);const go=()=>{while(process.stdout.write(s));process.stdout.once('drain',go)};go()")(request)), /model-failed/);
});

const answer = (content: string | null, more = {}) => reply({ choices: [{ finish_reason: "stop", message: { content }, ...more }], usage: { prompt_tokens: 10, completion_tokens: 7, cost: 0.002 } });
function chat(options: object, ...responses: (Response | Error)[]) {
  const sent: { url: string; init: RequestInit; body: Record<string, any> }[] = [];
  return { sent, model: chatModel({ apiKey: "test-key", model: "maker/small", ...options, fetch: async (url, init) => {
    sent.push({ url, init, body: JSON.parse(String(init.body)) });
    const next = responses[sent.length - 1];
    if (!next || next instanceof Error) throw next ?? new Error("unexpected call");
    return next;
  } }) };
}

test("chat: request shape, limits and what the call cost", async () => {
  const { model, sent } = chat({ effort: "medium", maxTokens: 9000 }, answer('{"ok":true}'));
  assert.deepEqual(await model(request), { json: { ok: true }, usage: { inputTokens: 10, outputTokens: 7, costUsd: 0.002 } });
  const { url, init, body } = sent[0]!;
  assert.equal(url, "https://openrouter.ai/api/v1/chat/completions");
  assert.equal((init.headers as Record<string, string>).authorization, "Bearer test-key");
  assert.deepEqual([body.max_completion_tokens, body.reasoning_effort, body.response_format.json_schema.strict], [9000, "medium", true]);
  const other = chat({ baseUrl: "https://api.example.com/v1/" }, answer("{}"));
  await other.model(request);
  assert.equal(other.sent[0]!.url, "https://api.example.com/v1/chat/completions");
});

test("chat: an empty answer is asked for again and paid for twice, a cut-off one and a timeout are not", async () => {
  const empty = chat({}, answer(null), answer('{"ok":1}'));
  assert.deepEqual((await empty.model(request)).usage, { inputTokens: 20, outputTokens: 14, costUsd: 0.004 });
  const cut = chat({}, answer('{"o', { finish_reason: "length" }), answer("{}"));
  assert.match(await problem(cut.model(request)), /ran out of tokens/);
  const slow = chat({}, Object.assign(new Error("too slow"), { name: "TimeoutError" }), answer("{}"));
  assert.match(await problem(slow.model(request)), /too slow/);
  assert.deepEqual([cut.sent.length, slow.sent.length], [1, 1]);
});
