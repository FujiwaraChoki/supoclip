import type { Readable, Writable } from "node:stream";

/** Chrome is gone or stopped answering. Work that hits this can be tried again in a fresh process. */
export class ChromeGone extends Error {
  override name = "ChromeGone";
}

export interface CdpEvent { method: string; params: any; sessionId?: string }

interface Pending { method: string; resolve(result: any): void; reject(error: Error): void; timer: NodeJS.Timeout }

/**
 * The Chrome DevTools Protocol over --remote-debugging-pipe: JSON messages separated by NUL bytes.
 * A pipe instead of a port means no other program on the machine can drive this Chrome,
 * and Chrome quits by itself when our process dies, however it dies.
 */
export class Connection {
  #input: Writable;
  #timeoutMs: number;
  #pending = new Map<number, Pending>();
  #listeners = new Set<(event: CdpEvent) => void>();
  #parts: Buffer[] = [];
  #nextId = 1;
  #closed: Error | undefined;

  constructor(input: Writable, output: Readable, timeoutMs: number) {
    this.#input = input;
    this.#timeoutMs = timeoutMs;
    output.on("data", (chunk: Buffer) => this.#read(chunk));
    for (const stream of [input, output]) {
      stream.on("error", (error) => this.close(new ChromeGone(`The connection to Chrome broke: ${error.message}`)));
      stream.on("close", () => this.close(new ChromeGone("Chrome closed the connection.")));
    }
  }

  send(method: string, params: object = {}, sessionId?: string): Promise<any> {
    if (this.#closed) return Promise.reject(this.#closed);
    const id = this.#nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.#pending.delete(id);
        reject(new ChromeGone(`Chrome did not answer ${method} within ${this.#timeoutMs / 1000} s.`));
      }, this.#timeoutMs);
      this.#pending.set(id, { method, resolve, reject, timer });
      this.#input.write(`${JSON.stringify({ id, method, params, sessionId })}\0`);
    });
  }

  /** Returns a function that stops listening. */
  listen(listener: (event: CdpEvent) => void): () => void {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  }

  /** Fails everything in flight and everything sent later with `reason`. The first reason wins. */
  close(reason: Error): void {
    if (this.#closed) return;
    this.#closed = reason;
    for (const { reject, timer } of this.#pending.values()) {
      clearTimeout(timer);
      reject(reason);
    }
    this.#pending.clear();
    this.#listeners.clear();
  }

  #read(chunk: Buffer): void {
    let from = 0;
    for (let end = chunk.indexOf(0); end >= 0; end = chunk.indexOf(0, from)) {
      this.#parts.push(chunk.subarray(from, end));
      const message = Buffer.concat(this.#parts).toString("utf8");
      this.#parts = [];
      from = end + 1;
      this.#dispatch(JSON.parse(message));
    }
    if (from < chunk.length) this.#parts.push(chunk.subarray(from));
  }

  #dispatch(message: any): void {
    if (message.id === undefined) {
      for (const listener of [...this.#listeners]) listener(message);
      return;
    }
    const call = this.#pending.get(message.id);
    if (!call) return;
    this.#pending.delete(message.id);
    clearTimeout(call.timer);
    if (message.error) call.reject(new Error(`${call.method}: ${message.error.message}`));
    else call.resolve(message.result);
  }
}
