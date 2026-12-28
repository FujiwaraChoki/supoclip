import assert from "node:assert/strict";
import { PassThrough } from "node:stream";
import { test } from "node:test";
import { ChromeGone, Connection, type CdpEvent } from "../../../src/capture/cdp.ts";

function connect(timeoutMs = 1000): { connection: Connection; sent: any[]; reply: PassThrough } {
  const input = new PassThrough();
  const reply = new PassThrough();
  const sent: any[] = [];
  input.on("data", (chunk) => { for (const text of String(chunk).split("\0")) if (text) sent.push(JSON.parse(text)); });
  return { connection: new Connection(input, reply, timeoutMs), sent, reply };
}

test("messages survive being cut anywhere, even inside a character, and being glued together", async () => {
  const { connection, reply } = connect();
  const events: CdpEvent[] = [];
  connection.listen((event) => events.push(event));
  const answers = Promise.all([connection.send("A"), connection.send("B")]);
  const bytes = Buffer.from(`${JSON.stringify({ id: 2, result: { text: "größer 🧠" } })}\0{"method":"Seen","params":{}}\0{"id":1,"result":{}}\0`);
  for (const byte of bytes) reply.write(Buffer.from([byte]));
  assert.deepEqual(await answers, [{}, { text: "größer 🧠" }]);
  assert.equal(events[0]!.method, "Seen");
});

test("an error names the command and is not a crash", async () => {
  const { connection, reply } = connect();
  const answer = connection.send("Page.navigate", {}, "S1");
  reply.write(`{"id":1,"error":{"message":"Invalid URL"}}\0`);
  await assert.rejects(answer, (error: Error) => !(error instanceof ChromeGone) && error.message === "Page.navigate: Invalid URL");
});

test("silence and a closed pipe both count as a crash, also for later commands", async () => {
  const slow = connect(20);
  await assert.rejects(slow.connection.send("Page.enable"), ChromeGone);
  const { connection, reply } = connect();
  const waiting = connection.send("Page.enable");
  reply.destroy();
  await assert.rejects(waiting, ChromeGone);
  await assert.rejects(connection.send("Page.enable"), ChromeGone);
});

test("the first reason for closing is the one reported", async () => {
  const { connection } = connect();
  const waiting = connection.send("Page.enable");
  connection.close(new Error("stopped by the user"));
  connection.close(new ChromeGone("Chrome quit."));
  await assert.rejects(waiting, /stopped by the user/);
});
