/**
 * Oracle Vector Agent extension for omp (Oh My Pi).
 *
 * Rewrites long `tool_result` text through the Python worker. omp outlines
 * source files, summarizes test runs, and caps searches itself, so only shell
 * output, whole-file reads, and MCP results are shaped. `local://` belongs to omp: the text
 * is also saved as an omp spill file, which omp's own tools can read. When
 * Oracle is not available, tool results stay as they are.
 */

import { readFile, stat } from "node:fs/promises";
import type { ExtensionAPI, ExtensionContext, ToolResultEvent } from "@oh-my-pi/pi-coding-agent";
import {
  VectorAgentWorker,
  contentText,
  inputPrice,
  isExcluded,
  isRecord,
  savingsText,
  stringField,
  type Operation,
  type SavingsReport,
  type ShapeContext,
  type ShapeOutcome,
  type ToolResult,
} from "../shared/worker.ts";

// Ranking a larger output would not finish within a hook's time budget.
const MAX_SPILL_BYTES = 4_000_000;

/** Tool output, separated from what omp wrote around it. */
interface Output {
  tool: "bash" | "read" | "mcp";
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
// `/oracle-vector-agent off`: nothing is shaped or stored, in subagents too.
let paused = false;
// Every result that was shaped, by `<session>/<spill>`.
const shapedSpills = new Map<string, Shaped>();

function sharedWorker(): VectorAgentWorker {
  worker ??= new VectorAgentWorker({ sessionId: "omp" });
  return worker;
}

/**
 * The After Hours viewer draws database activity from two kinds of session
 * entries. They hold IDs, fixed words, and sizes. The model never sees them.
 */
function afterHours(pi: ExtensionAPI, ctx: ExtensionContext) {
  const session = ctx.sessionManager.getSessionId();
  const append = (type: string, data: object) => {
    if (sharedWorker().afterHours && ctx.sessionManager.getSessionId() === session) pi.appendEntry(`after-hours:${type}`, data);
  };
  return {
    onOperation: (operation: Operation) => append("oracledb", operation),
    /** `shown` is what the model would have read without the cut. */
    shaped(callId: string, outcome: ShapeOutcome, length: number, shown: number): void {
      if (!sharedWorker().afterHours) return;
      const originalTokens = Math.round((outcome.in_tokens * Math.min(shown, length)) / length);
      const savedTokens = Math.max(0, originalTokens - outcome.out_tokens);
      const measured = ({ session: { in_tokens, saved_tokens } }: SavingsReport) => {
        const saved = Math.max(0, saved_tokens);
        const reduction = saved ? (100 * saved) / in_tokens : null;
        append("vector-reduction", { session, reduction, saved, callId, originalChars: shown, originalTokens, savedTokens });
      };
      // Runs beside the session. It fails when Oracle is unavailable or the session has ended.
      sharedWorker().savings(session).then(measured, () => {});
    },
  };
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
async function summarizedCheck(
  event: ToolResultEvent,
  ctx: ExtensionContext,
  onOperation: (operation: Operation) => void,
): Promise<string | undefined> {
  const command = stringField(event.input, "command");
  const meta = isRecord(event.details) ? event.details.meta : undefined;
  const minimized = isRecord(meta) ? meta.minimized : undefined;
  if (!command || !minimized) return undefined;
  const spill = stringField(minimized, "artifactId");
  const file = spill && (await ctx.sessionManager.getArtifactPath(spill));
  if (!file || (await stat(file)).size > MAX_SPILL_BYTES) return undefined;
  const text = await readFile(file, "utf8");
  return sharedWorker().observe({ tool: "bash", text, command, cwd: ctx.cwd }, ctx.sessionManager.getSessionId(), onOperation);
}

function splitNotices(lines: string[]): { body: string[]; notices: string[] } {
  let end = lines.length;
  while (end > 0 && /^(?:\s*|\[.{1,400}\])$/.test(lines[end - 1])) end -= 1;
  return { body: lines.slice(0, end), notices: lines.slice(end).filter((line) => line.trim()) };
}

/** The output of a command or of an MCP tool, whole even where omp cut it. */
async function longOutput(tool: "bash" | "mcp", event: ToolResultEvent, ctx: ExtensionContext): Promise<Output | undefined> {
  // The model is already reading an original.
  if (stringField(event.input, "command")?.includes("local://")) return undefined;
  const meta = isRecord(event.details) ? event.details.meta : undefined;
  if (isRecord(meta) && meta.minimized) return undefined;
  const { body, notices } = splitNotices(contentText(event.content).split("\n"));
  const limits = isRecord(meta) && isRecord(meta.limits) ? meta.limits : {};
  // omp left out the middle, or the ends of long lines, which breaks JSON.
  const cut = (isRecord(meta) && meta.truncation) || limits.columnTruncated;
  if (!cut) return { tool, body: body.join("\n"), notices };

  // Rank all of it, or a failure in the middle is lost.
  const spill = stringField(cut, "artifactId");
  const file = spill && (await ctx.sessionManager.getArtifactPath(spill));
  if (!file || (await stat(file)).size > MAX_SPILL_BYTES) return undefined;
  return {
    tool,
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
  // Read once per session: a new list applies to new sessions.
  let excluded: boolean | undefined;
  const leftAlone = (ctx: ExtensionContext) => (excluded ??= isExcluded(ctx.cwd));

  pi.on("session_start", (_event, ctx) => {
    if (ctx.agent.kind !== "main" || leftAlone(ctx)) return;
    sharedWorker().warm();
  });

  pi.on("session_shutdown", (_event, ctx) => {
    if (ctx.agent.kind !== "main") return;
    worker?.close();
    worker = undefined;
    paused = false;
    shapedSpills.clear();
  });

  pi.on("tool_result", async (event, ctx) => {
    // Code in an eval cell parses the results of its own tool calls.
    if (paused || event.parentToolCallId || leftAlone(ctx)) return undefined;
    const viewer = afterHours(pi, ctx);
    countRecall(event, ctx);
    const mcp = event.toolName.startsWith("mcp__");
    const output =
      event.toolName === "bash" || mcp
        ? await longOutput(mcp ? "mcp" : "bash", event, ctx)
        : event.toolName === "read"
          ? fileRead(event)
          : undefined;
    const others = event.content.filter((part) => part.type !== "text");
    if (!output) {
      reopenedLines(event, ctx);
      const note = event.toolName === "bash" ? await summarizedCheck(event, ctx, viewer.onOperation) : undefined;
      return note ? { content: [{ type: "text", text: `${note}\n${contentText(event.content)}` }, ...others] } : undefined;
    }

    const input: ToolResult = {
      tool: output.tool,
      text: output.body,
      command: mcp ? event.toolName : output.tool === "bash" ? stringField(event.input, "command") : undefined,
      path: mcp ? stringField(event.input, "path") : isRecord(event.details) ? stringField(event.details.readTarget, "path") : undefined,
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
      onOperation: viewer.onOperation,
    });
    if (outcome && !outcome.artifact_ref && !output.spill && outcome.text.endsWith(output.body)) {
      // Nothing was cut; the engine only put a note above the output.
      const note = outcome.text.slice(0, outcome.text.length - output.body.length);
      return { content: [{ type: "text", text: note + contentText(event.content) }, ...others] };
    }
    if (outcome && !outcome.artifact_ref && outcome.steps.includes("unwrapped")) {
      // The same text without the JSON around it: nothing to refer to.
      const text = [outcome.text, ...output.notices].join("\n");
      return text.length < contentText(event.content).length ? { content: [{ type: "text", text }, ...others] } : undefined;
    }
    const footer = outcome?.artifact_ref ? outcome.text.lastIndexOf(`\nFull output: ${outcome.artifact_ref}`) : -1;
    if (!outcome || footer < 0) return undefined;
    // The lines that the shaped text names are those of what the engine stored.
    const spill = outcome.original
      ? await ctx.sessionManager.saveArtifact(outcome.original)
      : (output.spill ?? (await ctx.sessionManager.saveArtifact(output.body)));
    if (!spill) return undefined;
    const text = [
      ...(output.header ? [output.header] : []),
      outcome.text.slice(0, footer),
      ...output.notices,
      `Full output: local://${spill}.log`,
    ].join("\n");
    if (text.length >= contentText(event.content).length) return undefined;

    shapedSpills.set(`${sessionId}/${spill}`, { artifact: outcome.artifact_ref!.replace(/:[^:/]*$/, "") });
    viewer.shaped(event.toolCallId, outcome, output.body.length, input.shown_chars ?? output.body.length);
    return { content: [{ type: "text", text }, ...others] };
  });

  async function showStats(ctx: ExtensionContext): Promise<void> {
    try {
      ctx.ui.notify(savingsText(await sharedWorker().savings(ctx.sessionManager.getSessionId())), "info");
    } catch (error) {
      ctx.ui.notify(`Oracle Vector Agent is unavailable: ${String(error)}`, "warning");
    }
  }

  pi.registerCommand("ova-stats", {
    description: "Show the tokens and cost Oracle Vector Agent saved, in this session and in total",
    handler: (_args, ctx) => showStats(ctx),
  });

  pi.registerCommand("oracle-vector-agent", {
    description: "off: leave tool results alone and store nothing until omp restarts; on: resume; without either, show the savings",
    handler: async (args, ctx) => {
      const state = args.trim();
      if (state === "on" || state === "off") paused = state === "off";
      if (leftAlone(ctx)) {
        ctx.ui.notify("Oracle Vector Agent leaves this directory alone. `oracle-vector-agent exclude` lists the directories.", "info");
        return;
      }
      if (paused) {
        ctx.ui.notify("Oracle Vector Agent is off. /oracle-vector-agent on resumes it.", "info");
        return;
      }
      await showStats(ctx);
    },
  });
}
