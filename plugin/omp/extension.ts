/**
 * Oracle Vector Agent extension for omp (Oh My Pi).
 *
 * Rewrites long `tool_result` text through the Python worker. omp outlines
 * source files, summarizes test runs, and caps searches itself, so only shell
 * output and whole-file reads are shaped. `local://` belongs to omp: the text
 * is also saved as an omp spill file, which omp's own tools can read. When
 * Oracle is not available, tool results stay as they are.
 */

import { readFile, stat } from "node:fs/promises";
import type { ExtensionAPI, ExtensionContext, ToolResultEvent } from "@oh-my-pi/pi-coding-agent";
import {
  VectorAgentWorker,
  contentText,
  inputPrice,
  isRecord,
  savingsStatus,
  savingsText,
  stringField,
  type ShapeContext,
  type ToolResult,
} from "../shared/worker.ts";

const STATUS_KEY = "oracle-vector-agent";
// Ranking a larger output would not finish within a hook's time budget.
const MAX_SPILL_BYTES = 4_000_000;

/** Tool output, separated from what omp wrote around it. */
interface Output {
  tool: "bash" | "read";
  body: string;
  /** The `[path#tag]` line that omp's hashline edits refer to. */
  header?: string;
  /** Closing lines such as `[exit code 1]`. */
  notices: string[];
  /** The omp spill file that already holds `body`. */
  spill?: string;
}

interface Shaped {
  /** The same text in Oracle, without a line range. */
  artifact: string;
}

// Subagents load the extension again in the same process. They share one
// worker, so that a fan-out does not open a database connection per agent.
let worker: VectorAgentWorker | undefined;
// Every result that was shaped, by `<session>/<spill>`.
const shapedSpills = new Map<string, Shaped>();

function sharedWorker(): VectorAgentWorker {
  worker ??= new VectorAgentWorker({ sessionId: "omp" });
  return worker;
}

/** Runs beside the session: a tool result never waits for the status bar. */
async function showSavings(ctx: ExtensionContext): Promise<void> {
  if (!ctx.hasUI) return;
  try {
    const report = await sharedWorker().savings(ctx.sessionManager.getSessionId());
    ctx.ui.setStatus(STATUS_KEY, savingsStatus(report));
  } catch {
    // Oracle is unavailable, or the session has ended.
  }
}

/** omp serves its own spill files, so tell the engine what the model read back. */
function countRecall(event: ToolResultEvent, ctx: ExtensionContext): void {
  let source: string | undefined;
  let range: string | undefined;
  if (event.toolName === "bash") {
    source = stringField(event.input, "command");
  } else if (event.toolName === "read" && isRecord(event.details)) {
    source = stringField(event.details.readTarget, "path");
    range = stringField(event.details.readTarget, "sel");
  }
  const spill = source?.match(/local:\/\/(\d+)\.log/);
  const sessionId = ctx.sessionManager.getSessionId();
  const shaped = spill && shapedSpills.get(`${sessionId}/${spill[1]}`);
  if (!shaped) return;
  // Which lines were missed teaches the ranker, so keep a plain line range.
  const ref = range && /^\d+-\d+$/.test(range) ? `${shaped.artifact}:${range}` : shaped.artifact;
  const { length } = contentText(event.content);
  sharedWorker().recordRecall(ref, length, sessionId, inputPrice(ctx.model), stringField(ctx.model, "id"));
  void showSavings(ctx);
}

/** Agents open a cut file again by asking `read` for a line range, which stays as it is. */
function reopenedLines(event: ToolResultEvent, ctx: ExtensionContext): void {
  const target = isRecord(event.details) ? event.details.readTarget : undefined;
  if (event.toolName !== "read" || !isRecord(target) || !target.sel) return;
  const path = stringField(target, "path");
  if (!path || /^[\w-]+:\/\//.test(path)) return;
  sharedWorker().reopened({ tool: "read", text: contentText(event.content), path }, ctx.sessionManager.getSessionId());
}

/** omp summarizes some test runs itself. Compare the full output it kept. */
async function summarizedCheck(event: ToolResultEvent, ctx: ExtensionContext): Promise<string | undefined> {
  const command = stringField(event.input, "command");
  const meta = isRecord(event.details) ? event.details.meta : undefined;
  const minimized = isRecord(meta) ? meta.minimized : undefined;
  if (!command || !minimized) return undefined;
  const spill = stringField(minimized, "artifactId");
  const file = spill && (await ctx.sessionManager.getArtifactPath(spill));
  if (!file || (await stat(file)).size > MAX_SPILL_BYTES) return undefined;
  const text = await readFile(file, "utf8");
  return sharedWorker().observe({ tool: "bash", text, command, cwd: ctx.cwd }, ctx.sessionManager.getSessionId());
}

function splitNotices(lines: string[]): { body: string[]; notices: string[] } {
  let end = lines.length;
  while (end > 0 && /^(?:\s*|\[.{1,400}\])$/.test(lines[end - 1])) end -= 1;
  return { body: lines.slice(0, end), notices: lines.slice(end).filter((line) => line.trim()) };
}

async function shellOutput(event: ToolResultEvent, ctx: ExtensionContext): Promise<Output | undefined> {
  // The model is already reading an original.
  if (stringField(event.input, "command")?.includes("local://")) return undefined;
  const meta = isRecord(event.details) ? event.details.meta : undefined;
  if (isRecord(meta) && meta.minimized) return undefined;
  const { body, notices } = splitNotices(contentText(event.content).split("\n"));
  if (!isRecord(meta) || !meta.truncation) return { tool: "bash", body: body.join("\n"), notices };

  // omp cut this output. Rank all of it, or a failure in the middle is lost.
  const spill = stringField(meta.truncation, "artifactId");
  const file = spill && (await ctx.sessionManager.getArtifactPath(spill));
  if (!file || (await stat(file)).size > MAX_SPILL_BYTES) return undefined;
  return {
    tool: "bash",
    body: await readFile(file, "utf8"),
    // The notice about the cut names the spill file; the new footer does too.
    notices: notices.filter((line) => !line.includes("local://")),
    spill,
  };
}

function fileRead(event: ToolResultEvent): Output | undefined {
  const details = isRecord(event.details) ? event.details : {};
  const target = details.readTarget;
  // Leave outlines, line ranges the model asked for, and `scheme://` paths.
  if (details.summary || !isRecord(target) || target.sel || /^[\w-]+:\/\//.test(stringField(target, "path") ?? "")) {
    return undefined;
  }
  const { body, notices } = splitNotices(contentText(event.content).split("\n"));
  const header = /^\[.+#[0-9A-Fa-f]+\]$/.test(body[0] ?? "") ? body.shift() : undefined;
  const bare: string[] = [];
  for (const line of body) {
    const match = /^(\d+)[|:](.*)$/s.exec(line);
    if (Number(match?.[1]) !== bare.length + 1) return undefined;
    bare.push(match![2]);
  }
  return { tool: "read", body: bare.join("\n"), header, notices };
}

/** What the session is about: the first and the latest prompt, and what the agent said since. */
function conversation(ctx: ExtensionContext): ShapeContext {
  const texts: string[] = [];
  let said = "";
  for (const entry of ctx.sessionManager.getBranch()) {
    if (entry.type !== "message") continue;
    if (entry.message.role === "assistant") said = contentText(entry.message.content).trim() || said;
    if (entry.message.role !== "user") continue;
    // In the main session, agent-attributed messages are job reports and
    // reminders. A subagent's whole task arrives as one.
    if (ctx.agent.kind === "main" && stringField(entry.message, "attribution") === "agent") continue;
    const text = contentText(entry.message.content);
    if (!text.trim()) continue;
    texts.push(text);
    said = "";
  }
  const messages = texts.slice(0, 1).map((content) => ({ role: "user", content }));
  if (said) messages.push({ role: "assistant", content: said });
  return { intent: texts.at(-1), messages };
}

export default function oracleVectorAgent(pi: ExtensionAPI): void {
  pi.on("session_start", (_event, ctx) => {
    if (ctx.agent.kind !== "main") return;
    sharedWorker().warm();
    void showSavings(ctx);
  });

  pi.on("session_shutdown", (_event, ctx) => {
    if (ctx.agent.kind !== "main") return;
    worker?.close();
    worker = undefined;
    shapedSpills.clear();
  });

  pi.on("tool_result", async (event, ctx) => {
    // Code in an eval cell parses the results of its own tool calls.
    if (event.parentToolCallId) return undefined;
    countRecall(event, ctx);
    const output =
      event.toolName === "bash" ? await shellOutput(event, ctx) : event.toolName === "read" ? fileRead(event) : undefined;
    const others = event.content.filter((part) => part.type !== "text");
    if (!output) {
      reopenedLines(event, ctx);
      const note = event.toolName === "bash" ? await summarizedCheck(event, ctx) : undefined;
      return note ? { content: [{ type: "text", text: `${note}\n${contentText(event.content)}` }, ...others] } : undefined;
    }

    const input: ToolResult = {
      tool: output.tool,
      text: output.body,
      command: output.tool === "bash" ? stringField(event.input, "command") : undefined,
      path: isRecord(event.details) ? stringField(event.details.readTarget, "path") : undefined,
      tool_call_id: event.toolCallId,
      // omp already cut what is in a spill file; claim only what is cut now.
      shown_chars: output.spill ? contentText(event.content).length : undefined,
      // omp asks the model to say in a few words what each call is for.
      purpose: stringField(event.input, "i"),
      cwd: ctx.cwd,
    };
    const sessionId = ctx.sessionManager.getSessionId();
    const outcome = await sharedWorker().shape(input, {
      ...conversation(ctx),
      sessionId,
      inputPrice: inputPrice(ctx.model),
      model: stringField(ctx.model, "id"),
    });
    if (outcome && !outcome.artifact_ref && !output.spill && outcome.text.endsWith(output.body)) {
      // Nothing was cut; the engine only put a note above the output.
      const note = outcome.text.slice(0, outcome.text.length - output.body.length);
      return { content: [{ type: "text", text: note + contentText(event.content) }, ...others] };
    }
    const footer = outcome?.artifact_ref ? outcome.text.lastIndexOf(`\nFull output: ${outcome.artifact_ref}`) : -1;
    if (!outcome || footer < 0) return undefined;
    const spill = output.spill ?? (await ctx.sessionManager.saveArtifact(output.body));
    if (!spill) return undefined;
    const text = [
      ...(output.header ? [output.header] : []),
      outcome.text.slice(0, footer),
      ...output.notices,
      `Full output: local://${spill}.log`,
    ].join("\n");
    if (text.length >= contentText(event.content).length) return undefined;

    shapedSpills.set(`${sessionId}/${spill}`, { artifact: outcome.artifact_ref!.replace(/:[^:/]*$/, "") });
    void showSavings(ctx);
    return { content: [{ type: "text", text }, ...others] };
  });

  pi.registerCommand("oracle-vector-agent", {
    description: "Show the tokens and cost Oracle Vector Agent saved, in this session and in total",
    handler: async (_args, ctx) => {
      try {
        ctx.ui.notify(savingsText(await sharedWorker().savings(ctx.sessionManager.getSessionId())), "info");
      } catch (error) {
        ctx.ui.notify(`Oracle Vector Agent is unavailable: ${String(error)}`, "warning");
      }
    },
  });
}
