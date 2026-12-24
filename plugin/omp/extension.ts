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
  isRecord,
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

// Subagents load the extension again in the same process. They share one
// worker, so that a fan-out does not open a database connection per agent.
let worker: VectorAgentWorker | undefined;

function sharedWorker(): VectorAgentWorker {
  worker ??= new VectorAgentWorker({ sessionId: "omp" });
  return worker;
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

/** What the session is about: the first and the latest prompt. */
function prompts(ctx: ExtensionContext): ShapeContext {
  const texts: string[] = [];
  for (const entry of ctx.sessionManager.getBranch()) {
    if (entry.type !== "message" || entry.message.role !== "user") continue;
    // In the main session, agent-attributed messages are job reports and
    // reminders. A subagent's whole task arrives as one.
    if (ctx.agent.kind === "main" && stringField(entry.message, "attribution") === "agent") continue;
    const text = contentText(entry.message.content);
    if (text.trim()) texts.push(text);
  }
  return { intent: texts.at(-1), messages: texts.slice(0, 1).map((content) => ({ role: "user", content })) };
}

export default function oracleVectorAgent(pi: ExtensionAPI): void {
  pi.on("session_start", (_event, ctx) => {
    if (ctx.agent.kind === "main") sharedWorker().warm();
  });

  pi.on("session_shutdown", (_event, ctx) => {
    if (ctx.agent.kind !== "main") return;
    worker?.close();
    worker = undefined;
  });

  pi.on("tool_result", async (event, ctx) => {
    // Code in an eval cell parses the results of its own tool calls.
    if (event.parentToolCallId) return undefined;
    const output =
      event.toolName === "bash" ? await shellOutput(event, ctx) : event.toolName === "read" ? fileRead(event) : undefined;
    if (!output) return undefined;

    const input: ToolResult = {
      tool: output.tool,
      text: output.body,
      command: output.tool === "bash" ? stringField(event.input, "command") : undefined,
      path: isRecord(event.details) ? stringField(event.details.readTarget, "path") : undefined,
      tool_call_id: event.toolCallId,
    };
    const sessionId = ctx.sessionManager.getSessionId();
    const outcome = await sharedWorker().shape(input, { ...prompts(ctx), sessionId });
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

    if (ctx.hasUI) {
      ctx.ui.setStatus(STATUS_KEY, `◆ Oracle Vector Agent: ${outcome.in_tokens} → ${outcome.out_tokens} tokens`);
    }
    return { content: [{ type: "text", text }, ...event.content.filter((part) => part.type !== "text")] };
  });

  pi.registerCommand("oracle-vector-agent", {
    description: "Show the tokens Oracle Vector Agent saved in this session",
    handler: async (_args, ctx) => {
      try {
        const stats = await sharedWorker().stats(ctx.sessionManager.getSessionId());
        ctx.ui.notify(`◆ Oracle Vector Agent: ${stats.saved_tokens} tokens saved in ${stats.events} tool results`, "info");
      } catch (error) {
        ctx.ui.notify(`Oracle Vector Agent is unavailable: ${String(error)}`, "warning");
      }
    },
  });
}
