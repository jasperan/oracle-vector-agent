/**
 * Oracle Vector Agent extension for pi.
 *
 * Rewrites long `tool_result` text through the Python worker and resolves
 * `local://` references through pi's own read tool. When Oracle is not
 * available, tool results stay as they are.
 */

import type { ExtensionAPI, ExtensionContext, ToolResultEvent } from "@earendil-works/pi-coding-agent";
import {
  VectorAgentWorker,
  contentText,
  isArtifactRef,
  isRecord,
  numberField,
  stringField,
  type ToolResult,
} from "../shared/worker.ts";

const STATUS_KEY = "oracle-vector-agent";
const TOOLS: Record<string, string> = {
  bash: "bash",
  powershell: "bash",
  read: "read",
  grep: "grep",
  find: "find",
  ls: "ls",
};
const CONTEXT_MESSAGES = 80;

function sessionMessages(ctx: ExtensionContext): unknown[] {
  return ctx.sessionManager
    .buildContextEntries()
    .filter((entry) => isRecord(entry) && entry.type === "message" && isRecord(entry.message))
    .slice(-CONTEXT_MESSAGES);
}

function describe(event: ToolResultEvent): ToolResult {
  const tool = TOOLS[event.toolName];
  const offset = numberField(event.input, "offset");
  return {
    tool,
    text: contentText(event.content),
    command: tool === "bash" ? stringField(event.input, "command") : undefined,
    path: stringField(event.input, "path"),
    tool_call_id: event.toolCallId,
    first_line: offset ?? 1,
    ranged: offset !== undefined || numberField(event.input, "limit") !== undefined,
  };
}

export default function oracleVectorAgent(pi: ExtensionAPI): void {
  let worker: VectorAgentWorker | undefined;
  let prompt = "";

  function workerFor(ctx: ExtensionContext): VectorAgentWorker {
    const sessionId = ctx.sessionManager.getSessionId();
    if (worker?.sessionId !== sessionId) {
      worker?.close();
      worker = new VectorAgentWorker({ sessionId });
    }
    return worker as VectorAgentWorker;
  }

  pi.on("input", (event) => {
    if (event.text.trim()) prompt = event.text;
    return undefined;
  });

  pi.on("session_start", (_event, ctx) => {
    workerFor(ctx).warm();
  });

  pi.on("session_shutdown", () => {
    worker?.close();
    worker = undefined;
  });

  pi.on("tool_result", async (event, ctx) => {
    if (!(event.toolName in TOOLS)) return undefined;
    const path = stringField(event.input, "path");
    if (event.toolName === "read" && isArtifactRef(path)) {
      try {
        const artifact = await workerFor(ctx).readArtifact(
          path,
          numberField(event.input, "offset"),
          numberField(event.input, "limit"),
        );
        return { content: [{ type: "text", text: artifact.text }], isError: false };
      } catch (error) {
        return { content: [{ type: "text", text: `Cannot read ${path}: ${String(error)}` }], isError: true };
      }
    }
    const outcome = await workerFor(ctx).shape(describe(event), { messages: sessionMessages(ctx), intent: prompt });
    if (!outcome) return undefined;
    if (ctx.hasUI) {
      ctx.ui.setStatus(STATUS_KEY, `◆ Oracle Vector Agent: ${outcome.in_tokens} → ${outcome.out_tokens} tokens`);
    }
    const images = event.content.filter((part) => part.type !== "text");
    return { content: [{ type: "text", text: outcome.text }, ...images] };
  });

  pi.registerCommand("oracle-vector-agent", {
    description: "Show the tokens Oracle Vector Agent saved in this session",
    handler: async (_args, ctx) => {
      try {
        const stats = await workerFor(ctx).stats();
        ctx.ui.notify(`◆ Oracle Vector Agent: ${stats.saved_tokens} tokens saved in ${stats.events} tool results`, "info");
      } catch (error) {
        ctx.ui.notify(`Oracle Vector Agent is unavailable: ${String(error)}`, "warning");
      }
    },
  });
}
