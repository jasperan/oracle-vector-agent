/**
 * Oracle Vector Agent plugin for DeepSeek Harness (`dsh`).
 *
 * `tools/post-execute` replaces long tool output with its shaped version, and
 * `tools/execute` answers a read of a `local://` reference from Oracle. When
 * Oracle is not available, tool results stay as they are.
 */

import { readFile, stat } from "node:fs/promises";
import {
  VectorAgentWorker,
  contentText,
  isArtifactRef,
  isRecord,
  numberField,
  stringField,
  type ToolResult,
} from "../shared/worker.ts";

const TOOLS: Record<string, string> = { bash: "bash", pwsh: "bash", read: "read", grep: "grep", glob: "glob" };
const CONTEXT_MESSAGES = 80;
// Ranking a larger output would not finish in time.
const MAX_SPILL_BYTES = 4_000_000;
// dsh tells the model to look for these last lines, so they stay as they are.
const MARKERS = /(?:\n\[(?:exit code|killed by signal|timed out after|stopped|sandbox)\b[^\n]*\])+$/;

interface Session {
  header: { id: string };
  deriveMessages(): unknown[];
  requestHeader(): { config?: { model?: string } } | undefined;
}

interface Execution {
  callId: string;
  name: string;
  arguments: unknown;
  agent?: { session: Session };
  /** Set for a call made by a program, whose value goes to that program and not to the model. */
  parent?: unknown;
}

interface Result {
  isError: boolean;
  content: unknown[];
  value?: unknown;
  error?: { message: string };
}

interface Decision {
  kind: string;
  content?: unknown[];
  value?: unknown;
}

interface Context {
  on(name: "tools/execute", listener: (exec: Execution, next: () => Promise<Result>) => Promise<Result>): void;
  on(
    name: "tools/post-execute",
    listener: (exec: Execution, result: Result, next: () => Promise<Decision>) => Promise<Decision>,
  ): void;
  effect(setup: () => () => void): void;
  workingDirectory: { get(session: Session): string };
}

/** Recent messages, without the context that dsh and its plugins add as if the user had said it. */
function conversation(session: Session): unknown[] {
  return session
    .deriveMessages()
    .filter((message) => !isRecord(message) || message.role !== "user" || stringField(message.source, "kind") === "user")
    .slice(-CONTEXT_MESSAGES);
}

/** One stream of a command: whole from the file dsh saved, when dsh cut it. */
async function stream(value: unknown): Promise<string> {
  const text = stringField(value, "text") ?? "";
  const spill = stringField(value, "spillPath");
  if (!isRecord(value) || value.truncated !== true || !spill) return text;
  try {
    if ((await stat(spill)).size <= MAX_SPILL_BYTES) return await readFile(spill, "utf8");
  } catch {
    // The command ran on another host; its file is not here.
  }
  return `${text}\n[output truncated; full output: ${spill}]`;
}

/** The output itself, and the closing lines dsh put under it. */
async function commandOutput(shown: string, value: unknown): Promise<[body: string, markers: string]> {
  const markers = shown.match(MARKERS)?.[0] ?? "";
  if (!isRecord(value) || !isRecord(value.stdout) || !isRecord(value.stderr)) {
    return [shown.slice(0, shown.length - markers.length), markers];
  }
  const [out, err] = await Promise.all([stream(value.stdout), stream(value.stderr)]);
  return [err ? `${out}${out && !out.endsWith("\n") ? "\n" : ""}[stderr]\n${err}` : out, markers];
}

/** The file's own lines, without the numbers and tags that dsh adds. */
function fileText(value: unknown): string | undefined {
  if (!isRecord(value) || !Array.isArray(value.lines)) return undefined;
  return value.lines.map((line) => stringField(line, "text") ?? "").join("\n");
}

export const name = "oracle-vector-agent";
export const inject = ["tools", "workingDirectory"];

export function apply(ctx: Context): void {
  // One plugin instance serves every session, subagents included.
  const worker = new VectorAgentWorker({ sessionId: "dsh" });
  worker.warm();
  ctx.effect(() => () => worker.close());

  ctx.on("tools/execute", async (exec, next) => {
    const path = stringField(exec.arguments, "file_path");
    if (exec.name !== "read" || !isArtifactRef(path)) return next();
    try {
      const found = await worker.readArtifact(
        path,
        numberField(exec.arguments, "offset"),
        numberField(exec.arguments, "limit"),
        undefined,
        exec.agent?.session.requestHeader()?.config?.model,
      );
      const lines = found.text.split("\n").map((text, index) => ({ number: found.start + index, text }));
      // dsh draws this value like a file and says which offset comes next. That
      // counts from the first line of the original, so name the original without a range.
      const whole = path.replace(/:\d+-\d+$/, "");
      return {
        isError: false,
        value: { path: whole, offset: found.start, lines, totalLines: found.total_lines },
        content: [{ type: "text", text: found.text }],
      };
    } catch (error) {
      const message = `Cannot read ${path}: ${String(error)}`;
      return { isError: true, error: { message }, content: [{ type: "text", text: `Error: ${message}` }] };
    }
  });

  ctx.on("tools/post-execute", async (exec, result, next) => {
    const decision = await next();
    const session = exec.agent?.session;
    const tool = TOOLS[exec.name] ?? (exec.name.startsWith("mcp__") ? "mcp" : undefined);
    if (!tool || !session || exec.parent || decision.kind !== "accept" || "value" in decision) return decision;
    const path = stringField(exec.arguments, "file_path") ?? stringField(exec.arguments, "path");
    if (tool === "read" && (result.isError || isArtifactRef(path))) return decision;

    const content = decision.content ?? result.content;
    const shown = contentText(content);
    // Another plugin's replacement is what counts, not the value underneath it.
    const value = decision.content ? undefined : result.value;
    let text = shown;
    let markers = "";
    if (tool === "bash") [text, markers] = await commandOutput(shown, value);
    else if (tool === "read") text = fileText(value) ?? shown;

    const offset = numberField(exec.arguments, "offset");
    const input: ToolResult = {
      tool,
      text,
      command: tool === "bash" ? stringField(exec.arguments, "command") : tool === "mcp" ? exec.name : undefined,
      path: tool === "read" ? (stringField(value, "path") ?? path) : path,
      tool_call_id: exec.callId,
      first_line: offset ?? 1,
      ranged: offset !== undefined || numberField(exec.arguments, "limit") !== undefined,
      shown_chars: shown.length,
      purpose: stringField(exec.arguments, "description"),
      cwd: stringField(value, "cwd") ?? ctx.workingDirectory.get(session),
    };
    const outcome = await worker.shape(input, {
      sessionId: session.header.id,
      messages: conversation(session),
      model: session.requestHeader()?.config?.model,
    });
    if (!outcome) return decision;
    const media = content.filter((part) => !(isRecord(part) && part.type === "text"));
    return { ...decision, content: [{ type: "text", text: outcome.text + markers }, ...media] };
  });
}
