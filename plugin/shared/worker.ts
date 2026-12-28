// Persistent bridge from a harness plugin to the Python worker.
// Node 22 type stripping and Bun both load this file without a build step.

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, dirname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

/** One tool result, described in the engine's terms. */
export interface ToolResult {
  tool: string;
  text: string;
  command?: string;
  path?: string;
  tool_call_id?: string;
  /** Source line number of the first line of `text`. */
  first_line?: number;
  /** The model asked for a line range itself. */
  ranged?: boolean;
  /** What the harness would have shown the model, when it cut `text` itself. */
  shown_chars?: number;
  /** What the agent said this one call is for. */
  purpose?: string;
  /** Working directory; the harness's own when it does not say. */
  cwd?: string;
}

export interface ShapeContext {
  sessionId?: string;
  messages?: unknown[];
  intent?: string;
  inputPrice?: number;
  /** Name of the model, for its token size. */
  model?: string;
  /** Called while the result is shaped, when `afterHours` is on. */
  onOperation?: (operation: Operation) => void;
}

export interface ShapeOutcome {
  text: string;
  steps: string[];
  /** Tokens of the whole text, and of what replaces it. */
  in_tokens: number;
  out_tokens: number;
  artifact_ref: string | null;
  /** What was stored, when that is not the text that was sent. Line numbers in `text` are about it. */
  original?: string | null;
}

/** A picture that reads the same as the original, in fewer pixels. */
export interface FittedImage {
  data: string;
  mime: string;
  width: number;
  height: number;
  original_width: number;
  original_height: number;
}

export interface Artifact {
  ref: string;
  text: string;
  start: number;
  end: number;
  total_lines: number;
  truncated: boolean;
}

export interface Savings {
  sessions: number;
  in_tokens: number;
  saved_tokens: number;
  /** Share of the original tokens, 0 to 1. */
  reduction: number;
  saved_usd: number;
}

export interface SavingsReport {
  session: Savings;
  total: Savings;
}

/** One database operation, as it starts and ends. Never its SQL or its values. */
export interface Operation {
  id: string;
  action: string;
  phase: string;
}

interface Pending {
  onOperation?: (operation: Operation) => void;
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
}

const REQUEST_TIMEOUT_MS = 20_000;
// After a failed start, give a stopped database a rest before trying again.
const RETRY_AFTER_MS = 30_000;
const LOCAL_REF = "local://";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function stringField(record: unknown, key: string): string | undefined {
  const value = isRecord(record) ? record[key] : undefined;
  return typeof value === "string" ? value : undefined;
}

export function numberField(record: unknown, key: string): number | undefined {
  const value = isRecord(record) ? record[key] : undefined;
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

export function isArtifactRef(path: string | undefined): path is string {
  return path !== undefined && path.startsWith(LOCAL_REF);
}

/** Join the text of content blocks; a plain string is returned as it is. */
export function contentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((part) => isRecord(part) && part.type === "text" && typeof part.text === "string")
    .map((part) => part.text as string)
    .join("\n");
}

/** USD per million input tokens. Routers list a negative price for "varies". */
export function inputPrice(model: unknown): number | undefined {
  const price = numberField(isRecord(model) ? model.cost : undefined, "input");
  return price !== undefined && price >= 0 ? price : undefined;
}

const tokens = (count: number) => count.toLocaleString("en-US");
const dollars = (value: number) => `$${value.toFixed(Math.abs(value) >= 1 ? 2 : 4)}`;

export function savingsText({ session, total }: SavingsReport): string {
  const line = (label: string, savings: Savings) =>
    `${label}: ${tokens(savings.saved_tokens)} tokens saved, ${Math.round(savings.reduction * 100)}% of long tool output, about ${dollars(savings.saved_usd)}`;
  return [
    "◆ Oracle Vector Agent",
    line("This session", session),
    `${line("All time", total)} in ${tokens(total.sessions)} sessions`,
  ].join("\n");
}

// A passing test run is short, yet it is what shows that a failure is gone.
const CHECK =
  /(?:^|[\s;&|/(])(?:pytest|py\.test|unittest|tox|nox|vitest|jest|tsc|vue-tsc|mypy|eslint|ruff\s+check|node\s.*--test|(?:cargo|go|deno|bun|npm|pnpm|yarn|make|just)\s+(?:run\s+)?(?:test|t|check|lint|vet|build|clippy|typecheck|type-check))(?=$|[\s:;&|)-])/;

/** The command may run tests, a type check, or a linter. */
export function isCheck(command: string | undefined): boolean {
  return command !== undefined && CHECK.test(command);
}

/** A program that prints files, somewhere in a shell command. */
const READER = /(?:^|[\s;&|(])(?:cat|sed|nl|head|tail|bat|less|more)\s/;

/** The engine opens these itself, so it does not matter what the harness showed. */
const DOCUMENT = /\.(?:pdf|docx|pptx|xlsx)$/i;

/** Mirrors the engine's own minimum, to skip a pointless round trip. */
export function worthShaping(text: string, command?: string, path?: string): boolean {
  if (text.length >= 4000 || isCheck(command) || DOCUMENT.test(path ?? "")) return true;
  return text.length >= 800 && text.split("\n", 20).length === 20;
}

/** Ignore anything on stdout that is not a frame, such as a uv notice. */
function parseFrame(line: string): Record<string, unknown> | undefined {
  try {
    const message: unknown = JSON.parse(line);
    return isRecord(message) ? message : undefined;
  } catch {
    return undefined;
  }
}

const real = (path: string) => {
  const absolute = resolve(path.replace(/^~(?=$|[\\/])/, homedir()));
  return existsSync(absolute) ? realpathSync(absolute) : absolute;
};

/** The user keeps this directory out. The engine checks again; this saves starting it. */
export function isExcluded(cwd: string): boolean {
  let listed = process.env.ORACLE_VECTOR_AGENT_EXCLUDE?.split(delimiter);
  if (!listed) {
    const home = process.env.ORACLE_VECTOR_AGENT_HOME || join(homedir(), ".oracle-vector-agent");
    try {
      const config: unknown = JSON.parse(readFileSync(process.env.ORACLE_VECTOR_AGENT_CONFIG || join(home, "config.json"), "utf8"));
      if (isRecord(config) && Array.isArray(config.exclude)) listed = config.exclude.map(String);
    } catch {
      return false; // No config file: nothing is excluded.
    }
  }
  const place = real(cwd);
  return (listed ?? []).map(real).some((directory) => place === directory || place.startsWith(directory.replace(/[\\/]$/, "") + sep));
}

function packageRoot(): string {
  // <root>/plugin/shared/worker.ts, possibly reached through a symlink.
  return resolve(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..");
}

function workerCommand(root: string): string[] {
  const windows = process.platform === "win32";
  const venv = resolve(root, "python", ".venv", windows ? "Scripts/python.exe" : "bin/python");
  const python = process.env.ORACLE_VECTOR_AGENT_PYTHON || (existsSync(venv) ? venv : undefined);
  if (python) return [python, "-m", "oracle_vector_agent"];
  const launcher = resolve(root, "plugin", "bin", "oracle-vector-agent");
  if (!windows) return ["sh", launcher];
  return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", `${launcher}.ps1`];
}

function workerOptions(maxRerankItems?: number): string[] {
  const options: string[] = [];
  // Given first: argparse lets a later flag from the environment win.
  if (maxRerankItems) options.push("--max-rerank-items", String(maxRerankItems));
  for (const [name, flag] of [
    ["RERANKER_MODEL", "--reranker-model"],
    ["ALPHA", "--alpha"],
    ["TEMPERATURE", "--temperature"],
    ["MAX_RERANK_ITEMS", "--max-rerank-items"],
  ]) {
    const value = process.env[`ORACLE_VECTOR_AGENT_${name}`];
    if (value) options.push(flag, value);
  }
  if (process.env.ORACLE_VECTOR_AGENT_FULL_STACK === "1") options.push("--vector", "--memory");
  return options;
}

/** One Python worker with one database connection, restarted when it dies. */
export class VectorAgentWorker {
  readonly sessionId: string;
  /** The user wants database activity in the session, for the After Hours viewer. */
  afterHours = false;
  readonly #debug = process.env.ORACLE_VECTOR_AGENT_DEBUG === "1";
  readonly #timeoutMs: number;
  readonly #options: string[];
  #child: ChildProcessWithoutNullStreams | undefined;
  #ready: Promise<ChildProcessWithoutNullStreams> | undefined;
  #pending = new Map<number, Pending>();
  #nextId = 1;
  #closed = false;
  #failedAt = -Infinity;
  #failure: Error | undefined;
  readonly #cutSessions = new Set<string>();

  constructor(options: { sessionId: string; timeoutMs?: number; maxRerankItems?: number }) {
    this.sessionId = options.sessionId;
    this.#timeoutMs = options.timeoutMs ?? REQUEST_TIMEOUT_MS;
    this.#options = workerOptions(options.maxRerankItems);
  }

  /** Start in the background, so the first tool result does not wait for it. */
  warm(): void {
    this.#start().catch(() => undefined);
  }

  #log(message: string): void {
    if (this.#debug) console.error(`[oracle-vector-agent] ${message}`);
  }

  #start(): Promise<ChildProcessWithoutNullStreams> {
    if (this.#closed) return Promise.reject(new Error("worker is closed"));
    if (this.#ready) return this.#ready;
    if (this.#failure && Date.now() - this.#failedAt < RETRY_AFTER_MS) return Promise.reject(this.#failure);
    this.#ready = this.#spawn().catch((error: Error) => {
      this.#failure = error;
      this.#failedAt = Date.now();
      this.#ready = undefined;
      this.#log(error.message);
      throw error;
    });
    return this.#ready;
  }

  #spawn(): Promise<ChildProcessWithoutNullStreams> {
    const root = packageRoot();
    const [command, ...prefix] = workerCommand(root);
    const source = resolve(root, "python", "src");
    const child = spawn(command, [...prefix, "worker", "--session", this.sessionId, ...this.#options], {
      cwd: root,
      env: {
        ...process.env,
        PYTHONPATH: process.env.PYTHONPATH ? `${source}${delimiter}${process.env.PYTHONPATH}` : source,
      },
      stdio: ["pipe", "pipe", "pipe"],
    });
    this.#child = child;
    // A worker that dies mid-write raises EPIPE here. Unhandled, that would
    // take the harness down; the exit handler reports the failure.
    child.stdin.on("error", () => undefined);

    return new Promise((ready, failed) => {
      let stderr = "";
      child.stderr.setEncoding("utf8").on("data", (chunk: string) => {
        stderr = (stderr + chunk).slice(-2000);
        this.#log(chunk.trimEnd());
      });
      let buffered = "";
      child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
        const lines = (buffered + chunk).split("\n");
        buffered = lines.pop() ?? "";
        for (const line of lines) {
          const message = parseFrame(line);
          if (!message) continue;
          if (message.event === "ready") {
            this.afterHours = message.after_hours === true;
            ready(child);
          } else if (message.event === "operation") this.#operation(message);
          else if (message.event === "error") failed(new Error(String(message.error)));
          else this.#settle(message);
        }
      });
      const ended = (error: Error) => {
        failed(error);
        if (this.#child !== child) return;
        this.#child = undefined;
        this.#ready = undefined;
        for (const pending of this.#pending.values()) pending.reject(error);
        this.#pending.clear();
      };
      child.on("error", ended);
      child.on("exit", (code, signal) => ended(new Error(`worker exited (${code ?? signal}): ${stderr.trim()}`)));
    });
  }

  #operation({ request, id, action, phase }: Record<string, unknown>): void {
    this.#pending.get(Number(request))?.onOperation?.({ id: String(id), action: String(action), phase: String(phase) });
  }

  #settle(message: Record<string, unknown>): void {
    const pending = this.#pending.get(Number(message.id));
    if (!pending) return;
    if (message.ok === true) pending.resolve(message.result);
    else pending.reject(new Error(String(message.error)));
  }

  /** Send one request. The timeout covers worker startup as well. */
  async #request<T>(op: string, payload: Record<string, unknown>, onOperation?: Pending["onOperation"]): Promise<T> {
    const id = this.#nextId++;
    const deadline = (Date.now() + this.#timeoutMs) / 1000;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const expired = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${op} timed out after ${this.#timeoutMs} ms`)), this.#timeoutMs);
    });
    const answered = this.#start().then((child) => {
      return new Promise<unknown>((resolveRequest, reject) => {
        this.#pending.set(id, { resolve: resolveRequest, reject, onOperation });
        child.stdin.write(`${JSON.stringify({ id, op, deadline, session_id: this.sessionId, ...payload })}\n`);
      });
    });
    try {
      return (await Promise.race([answered, expired])) as T;
    } finally {
      clearTimeout(timer);
      this.#pending.delete(id);
    }
  }

  /**
   * Shape a tool result. `undefined` means: keep the original, because it is
   * small, already dense, or Oracle is unavailable.
   */
  async shape(input: ToolResult, context: ShapeContext = {}): Promise<ShapeOutcome | undefined> {
    const sessionId = context.sessionId ?? this.sessionId;
    if (!worthShaping(input.text, input.command, input.tool === "read" ? input.path : undefined)) {
      this.reopened(input, sessionId);
      return undefined;
    }
    try {
      const outcome = await this.#request<ShapeOutcome>("shape", {
        input: { cwd: process.cwd(), ...input },
        messages: context.messages,
        intent: context.intent,
        input_price: context.inputPrice,
        model: context.model,
        session_id: sessionId,
      }, context.onOperation);
      if (outcome.artifact_ref) this.#cutSessions.add(sessionId);
      return outcome.steps.length > 0 ? outcome : undefined;
    } catch (error) {
      this.#log(`kept the original output: ${String(error)}`);
      return undefined;
    }
  }

  /** `undefined` means: keep the picture, because a smaller one would lose something or save nothing. */
  async fitImage(
    data: string,
    context: { path?: string; toolCallId?: string; inputPrice?: number; model?: string },
  ): Promise<FittedImage | undefined> {
    try {
      const { path, toolCallId, inputPrice, model } = context;
      const payload = { data, path, tool_call_id: toolCallId, input_price: inputPrice, model };
      return (await this.#request<FittedImage | null>("fit_image", payload)) ?? undefined;
    } catch (error) {
      this.#log(`kept the original picture: ${String(error)}`);
      return undefined;
    }
  }

  /** A read that stays as it is may show lines that were just cut. Nobody waits for the answer. */
  reopened(input: ToolResult, sessionId: string): void {
    if (!this.#cutSessions.has(sessionId) || (input.tool !== "read" && !READER.test(input.command ?? ""))) return;
    this.#request("reopened", { input, session_id: sessionId }).catch((error) =>
      this.#log(`could not record reopened lines: ${String(error)}`),
    );
  }

  /**
   * Compare a check with its last run, for output that stays as it is.
   * `undefined` when there is nothing to say.
   */
  async observe(
    input: ToolResult,
    sessionId = this.sessionId,
    onOperation?: Pending["onOperation"],
  ): Promise<string | undefined> {
    if (!isCheck(input.command)) return undefined;
    try {
      const payload = { input: { cwd: process.cwd(), ...input }, session_id: sessionId };
      return (await this.#request<{ note: string }>("observe", payload, onOperation)).note || undefined;
    } catch (error) {
      this.#log(`could not compare a check: ${String(error)}`);
      return undefined;
    }
  }

  /** Return stored lines for the model; they count against the savings. */
  readArtifact(ref: string, offset?: number, limit?: number, price?: number, model?: string): Promise<Artifact> {
    return this.#request<Artifact>("read_artifact", { ref, offset, limit, input_price: price, model });
  }

  /** Count a recall that the harness served from its own copy. */
  recordRecall(ref: string, chars: number, sessionId: string, price?: number, model?: string): void {
    this.#request("record_recall", { ref, chars, session_id: sessionId, input_price: price, model }).catch((error) =>
      this.#log(`could not record a recall: ${String(error)}`),
    );
  }

  savings(sessionId = this.sessionId): Promise<SavingsReport> {
    return this.#request<SavingsReport>("savings", { session_id: sessionId });
  }

  /** End the worker. It exits when its stdin closes; a wedged one is killed. */
  close(): void {
    this.#closed = true;
    const child = this.#child;
    if (!child) return;
    child.stdin.end();
    setTimeout(() => child.kill(), 2000).unref();
  }
}
