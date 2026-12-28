import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { FleeceError } from "../errors.ts";
import type { Model, ModelReply, ModelRequest } from "../types.ts";

/** Leaves room for thinking, which counts towards it. Without streaming, much more could outlast the connection. */
const MAX_TOKENS = 16_000;
const ATTEMPTS = 3;
const TIMEOUT = 280_000;
/** Characters. A program that prints without end would fill our memory. */
const MAX_ANSWER = 4_000_000;

interface HttpOptions {
  apiKey: string;
  /** Tokens one answer may have, thinking included. This is what limits the price of a call. Default 16000. */
  maxTokens?: number;
  /** Milliseconds one call may take. Default 280000. */
  timeoutMs?: number;
  /** Replaces the global fetch, for proxies and tests. */
  fetch?: (url: string, init: RequestInit) => Promise<Response>;
}
export interface AnthropicOptions extends HttpOptions { /** For example "claude-opus-5-6". */ model: string }
export interface ChatOptions extends HttpOptions {
  /** As the provider calls it, for example "openai/gpt-6-luna". */
  model: string;
  /** Where the API lives, up to "/chat/completions". Default: OpenRouter. */
  baseUrl?: string;
  /** How long a reasoning model thinks. Default: what the provider does by itself. */
  effort?: "none" | "minimal" | "low" | "medium" | "high";
}

type Tokens = NonNullable<ModelReply["usage"]>;
/** What one HTTP answer came to: the text, or why there is none and whether asking again may help. */
type Outcome = { usage: Tokens } & ({ text: string } | { trouble: string; fix?: string; again: boolean });
interface Api { name: string; url: string; headers: Record<string, string>; body: object; read: (reply: unknown) => Outcome }

/** Sends a request, waits and tries again when the provider is busy, and adds up what every attempt used. */
async function call({ name, url, headers, body, read }: Api, step: string, { fetch: send = fetch, timeoutMs }: HttpOptions, signal?: AbortSignal): Promise<ModelReply> {
  let usage: Tokens = { inputTokens: 0, outputTokens: 0 };
  let trouble = "", fix = "Check the API key, the model name and the account's limits, then run it again.";
  for (let attempt = 1; attempt <= ATTEMPTS; attempt++) {
    let response: Response, reply: unknown;
    try {
      response = await send(url, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body), signal: withLimit(signal, timeoutMs) });
      if (response.ok) reply = await response.json();
    } catch (error) {
      signal?.throwIfAborted();
      trouble = `${name} could not be reached: ${message(error)}`;
      // What took too long once would do so again.
      if (error instanceof Error && error.name === "TimeoutError") break;
      if (attempt < ATTEMPTS) await sleep(1000 * attempt, undefined, { signal });
      continue;
    }
    if (!response.ok) {
      trouble = `${name} answered ${response.status}: ${await errorText(response)}`;
      if (response.status !== 429 && response.status < 500) break;
      if (attempt < ATTEMPTS) await sleep(Math.min(30, Number(response.headers.get("retry-after")) || 2 ** attempt) * 1000, undefined, { signal });
      continue;
    }
    const outcome = read(reply);
    usage = {
      inputTokens: usage.inputTokens + outcome.usage.inputTokens, outputTokens: usage.outputTokens + outcome.usage.outputTokens,
      ...(outcome.usage.costUsd === undefined ? {} : { costUsd: (usage.costUsd ?? 0) + outcome.usage.costUsd }),
    };
    if ("text" in outcome) return { json: parse(outcome.text, step), usage };
    trouble = outcome.trouble;
    fix = outcome.fix ?? fix;
    if (!outcome.again) break;
  }
  throw failed(step, trouble, fix);
}

const TOO_LONG = "The answer got too long. Use a shorter video, or allow more tokens.";
const REFUSED = "The model does not want to work on this footage. Use another model, or write the scenes yourself.";
const base64 = async (path: string): Promise<string> => (await readFile(path)).toString("base64");

/** Claude through the Messages API, with the answer held to the request's JSON Schema. */
export function anthropicModel(options: AnthropicOptions): Model {
  return async (request, signal) => call({
    name: "The Claude API", url: "https://api.anthropic.com/v1/messages",
    headers: { "x-api-key": options.apiKey, "anthropic-version": "2026-10-21" },
    body: {
      model: options.model, max_tokens: options.maxTokens ?? MAX_TOKENS,
      // The system prompt holds the template catalogue and is the same for the repair call and the next video.
      system: [{ type: "text", text: request.system, cache_control: { type: "ephemeral" } }],
      messages: [{ role: "user", content: [
        ...await Promise.all((request.images ?? []).map(async ({ path, mediaType }) => ({ type: "image", source: { type: "base64", media_type: mediaType, data: await base64(path) } }))),
        { type: "text", text: request.text },
      ] }],
      output_config: { format: { type: "json_schema", schema: request.schema } },
    },
    read: (json) => {
      const reply = json as {
        content?: { type: string; text?: string }[]; stop_reason?: string;
        usage?: { input_tokens?: number; output_tokens?: number; cache_creation_input_tokens?: number; cache_read_input_tokens?: number };
      };
      const u = reply.usage ?? {};
      const usage = { inputTokens: (u.input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0) + (u.cache_read_input_tokens ?? 0), outputTokens: u.output_tokens ?? 0 };
      if (reply.stop_reason === "end_turn") return { usage, text: reply.content?.findLast((c) => c.type === "text")?.text ?? "" };
      const fix = { refusal: REFUSED, max_tokens: TOO_LONG }[reply.stop_reason ?? ""];
      return { usage, trouble: `Claude stopped with "${reply.stop_reason}" instead of finishing its answer.`, ...(fix ? { fix } : {}), again: reply.stop_reason === "schema_enforcement_failed" };
    },
  }, request.step, options, signal);
}

/** Every provider that speaks the Chat Completions API and holds answers to a JSON Schema: OpenRouter, OpenAI and many others. */
export function chatModel(options: ChatOptions): Model {
  return async (request, signal) => call({
    name: options.model, url: `${(options.baseUrl ?? "https://openrouter.ai/api/v1").replace(/\/+$/, "")}/chat/completions`,
    headers: { authorization: `Bearer ${options.apiKey}` },
    body: {
      model: options.model, max_completion_tokens: options.maxTokens ?? MAX_TOKENS,
      ...(options.effort ? { reasoning_effort: options.effort } : {}),
      messages: [{ role: "system", content: request.system }, { role: "user", content: [
        ...await Promise.all((request.images ?? []).map(async ({ path, mediaType }) => ({ type: "image_url", image_url: { url: `data:${mediaType};base64,${await base64(path)}` } }))),
        { type: "text", text: request.text },
      ] }],
      response_format: { type: "json_schema", json_schema: { name: request.step, strict: true, schema: request.schema } },
    },
    read: (json) => {
      const reply = json as {
        choices?: { finish_reason?: string; message?: { content?: string | null; refusal?: string | null } }[];
        usage?: { prompt_tokens?: number; completion_tokens?: number; /** OpenRouter only. */ cost?: number };
        error?: { message?: string };
      };
      const [choice] = reply.choices ?? [], u = reply.usage ?? {}, text = choice?.message?.content;
      const usage = { inputTokens: u.prompt_tokens ?? 0, outputTokens: u.completion_tokens ?? 0, ...(u.cost === undefined ? {} : { costUsd: u.cost }) };
      if (choice?.message?.refusal || choice?.finish_reason === "content_filter") return { usage, trouble: `${options.model} refused.`, fix: REFUSED, again: false };
      if (choice?.finish_reason === "length") return { usage, trouble: `${options.model} ran out of tokens before it finished its answer.`, fix: TOO_LONG, again: false };
      // Routers report a provider that broke off with status 200 and nothing in it.
      return text ? { usage, text } : { usage, trouble: `${options.model} gave an empty answer${reply.error?.message ? `: ${reply.error.message}` : "."}`, again: true };
    },
  }, request.step, options, signal);
}

/**
 * Any other model: the request goes to a program as JSON on stdin, and its stdout is the answer,
 * either `{ "json": …, "usage": … }` or just the answer itself.
 */
export function commandModel(command: string, args: string[] = []): Model {
  return (request, stop) => new Promise<ModelReply>((resolve, reject) => {
    const fix = `Run ${command} by hand with a request on stdin and make it print only JSON.`;
    const child = spawn(command, args, { stdio: ["pipe", "pipe", "pipe"], signal: withLimit(stop) });
    let out = "", log = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
      out += chunk;
      if (out.length > MAX_ANSWER) child.kill("SIGKILL");
    });
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => { log = (log + chunk).slice(-1000); });
    child.stdin.on("error", () => {}); // a program that exits without reading is reported by its exit code
    child.once("error", (error) => reject(failed(request.step, error.name === "AbortError" ? `${command} gave no answer within ${TIMEOUT / 1000} seconds.` : `${command} could not be started: ${error.message}`, fix)));
    child.once("close", (code, signal) => {
      if (code !== 0) return reject(failed(request.step, `${command} ended with ${signal ?? `code ${code}`}: ${log.trim() || "no message"}`, fix));
      try {
        const answer = parse(out, request.step);
        const wrapped = typeof answer === "object" && answer !== null && "json" in answer;
        resolve(wrapped ? answer as ModelReply : { json: answer });
      } catch (error) { reject(error); }
    });
    child.stdin.end(JSON.stringify(request));
  });
}

const withLimit = (signal?: AbortSignal, timeoutMs = TIMEOUT): AbortSignal => AbortSignal.any([AbortSignal.timeout(timeoutMs), ...(signal ? [signal] : [])]);

function parse(text: string, step: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    throw failed(step, `The answer is not JSON: "${text.trim().slice(0, 120)}"`, "Run it again, or use a model that supports JSON Schema output.");
  }
}

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error));

async function errorText(response: Response): Promise<string> {
  const text = await response.text();
  try {
    return (JSON.parse(text) as { error?: { message?: string } }).error?.message ?? text.slice(0, 200);
  } catch {
    return text.slice(0, 200);
  }
}

const failed = (step: ModelRequest["step"], text: string, fix: string): FleeceError =>
  new FleeceError({ code: "model-failed", severity: "error", where: `model.${step}`, message: text, fix });
