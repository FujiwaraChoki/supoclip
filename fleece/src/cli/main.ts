#!/usr/bin/env node
import { parseArgs } from "node:util";
import { FleeceError, formatProblem, hasErrors, type Problem } from "../errors.ts";
import { suggest } from "../nearest.ts";
import { engineVersion } from "../package.ts";
import { parseConfig, usageProblem, type Command, type Outcome, type Values } from "./command.ts";
import { analyze, words } from "./media-commands.ts";
import { newTemplate, schema, templates } from "./template-commands.ts";
import { check, pick, plan, preview, render, review, tighten } from "./video-commands.ts";
import { doctor } from "./doctor.ts";

const COMMANDS: Record<string, Command> = { check, preview, render, plan, pick, tighten, review, analyze, words, templates, new: newTemplate, schema, doctor };

const overview = (): string => `Fleece ${engineVersion()}: footage, words and HTML scenes to a finished vertical video.

Usage: fleece <command> [options]

${Object.entries(COMMANDS).map(([name, c]) => `  ${`${name} ${c.usage}`.padEnd(40)} ${c.summary}`).join("\n")}

Every command takes --json (one JSON object on stdout) and --help. The exit code is 1 when something is wrong.
Start with: fleece doctor, fleece templates, fleece check video.html`;

function help(name: string, command: Command): string {
  const options = Object.entries({ ...command.options, json: { type: "boolean" as "boolean" | "string", short: undefined, help: "Print one JSON object instead of text." } })
    .map(([option, { type, short, help: text }]) => `  ${`${short ? `-${short}, ` : ""}--${option}${type === "string" ? " <value>" : ""}`.padEnd(28)} ${text}`);
  return `${command.summary}\n\nUsage: fleece ${name} ${command.usage}\n\n${options.join("\n")}\n\nExamples:\n${command.examples.map((e) => `  ${e}`).join("\n")}`;
}

async function run(argv: string[], signal: AbortSignal): Promise<Outcome> {
  const [name = "help", ...rest] = argv;
  if (name === "--version" || name === "-v") return { data: { version: engineVersion() }, text: engineVersion() };
  if (["help", "--help", "-h"].includes(name)) return { data: { commands: Object.keys(COMMANDS) }, text: overview() };
  const command = Object.hasOwn(COMMANDS, name) ? COMMANDS[name]! : undefined;
  if (!command) throw new FleeceError(usageProblem(`There is no command "${name}".`, suggest(name, Object.keys(COMMANDS))));

  const options = parseConfig(command);
  const { values, positionals, tokens } = parseArgs({ args: rest, options, allowPositionals: true, strict: false, tokens: true });
  for (const token of tokens) {
    if (token.kind !== "option") continue;
    const option = Object.hasOwn(options, token.name) ? options[token.name] : undefined;
    if (!option) throw new FleeceError(usageProblem(`fleece ${name} has no option ${token.rawName}.`, suggest(token.name, Object.keys(options)).replace(/"(\S+)"/, "--$1")));
    // Without this, "--crf --json" would take "--json" for the value.
    const forgotten = token.value ? !token.inlineValue && token.value.startsWith("--") : token.value === undefined || !command.options?.[token.name]?.empty;
    if (option.type === "string" && forgotten) throw new FleeceError(usageProblem(`${token.rawName} needs a value.`, `Write ${token.rawName} <value>.`));
  }
  if (values.help) return { data: { help: help(name, command) }, text: help(name, command) };
  const [least, most] = command.arity;
  if (positionals.length < least || positionals.length > most) {
    throw new FleeceError(usageProblem(`fleece ${name} takes ${command.usage || "no arguments"}.`, `For example: ${command.examples[0]}`));
  }
  return command.run(positionals, values as Values, signal);
}

async function main(argv: string[]): Promise<void> {
  const json = argv.includes("--json");
  // Aborting lets every module take its processes and temporary files along.
  const stop = new AbortController();
  const signals = ["SIGINT", "SIGTERM", "SIGHUP"] as const;
  for (const signal of signals) process.on(signal, () => stop.abort(new Error(`Stopped by ${signal}.`)));

  let outcome: Outcome;
  try {
    outcome = await run(argv, stop.signal);
    stop.signal.throwIfAborted();
  } catch (error) {
    if (stop.signal.aborted) {
      console.error((stop.signal.reason as Error).message);
      process.exit(130);
    }
    const problems: Problem[] = error instanceof FleeceError ? error.problems : [{
      code: "unexpected", severity: "error", where: "fleece", message: error instanceof Error ? error.stack ?? error.message : String(error),
      fix: "This is a bug in Fleece. Report it with the command and the project.",
    }];
    outcome = { data: {}, problems, failed: true };
  }
  const { data, text, problems = [], failed = hasErrors(problems) } = outcome;
  if (json) console.log(JSON.stringify({ ok: !failed, ...data, problems }, null, 2));
  else {
    if (problems.length > 0) console.error(problems.map(formatProblem).join("\n"));
    if (text) console.log(text);
  }
  process.exitCode = failed ? 1 : 0;
}

await main(process.argv.slice(2));
