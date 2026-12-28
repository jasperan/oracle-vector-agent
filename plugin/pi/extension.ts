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
  inputPrice,
  isArtifactRef,
  isRecord,
  numberField,
  savingsText,
  stringField,
  type ToolResult,
} from "../shared/worker.ts";

const TOOLS: Record<string, string> = {
  bash: "bash",
  powershell: "bash",
  read: "read",
  grep: "grep",
  find: "find",
  ls: "ls",
};
const CONTEXT_MESSAGES = 80;
const SHRUNK = "[Shown in fewer pixels. Crop the file to see a detail larger.]";

function sessionMessages(ctx: ExtensionContext): unknown[] {
  return ctx.sessionManager
    .buildContextEntries()
    .filter((entry) => isRecord(entry) && entry.type === "message" && isRecord(entry.message))
    .slice(-CONTEXT_MESSAGES);
}

function describe(event: ToolResultEvent, cwd: string | undefined): ToolResult {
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
    ...(cwd ? { cwd } : {}),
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
          inputPrice(ctx.model),
          stringField(ctx.model, "id"),
        );
        return { content: [{ type: "text", text: artifact.text }], isError: false };
      } catch (error) {
        return { content: [{ type: "text", text: `Cannot read ${path}: ${String(error)}` }], isError: true };
      }
    }
    const outcome = await workerFor(ctx).shape(describe(event, ctx.cwd), {
      messages: sessionMessages(ctx),
      intent: prompt,
      inputPrice: inputPrice(ctx.model),
      model: stringField(ctx.model, "id"),
    });
    const others = event.content.filter((part) => part.type !== "text");
    const images = await Promise.all(others.map((part) => fitted(part, event, ctx)));
    if (!outcome && images.every((part, index) => part === others[index])) return undefined;
    const notes = images.flatMap((part, index) => (part === others[index] ? [] : [SHRUNK]));
    const text = [outcome?.text ?? contentText(event.content), ...notes].filter(Boolean).join("\n");
    return { content: [{ type: "text", text }, ...images], ...(outcome?.steps.includes("document") ? { isError: false } : {}) };
  });

  type Part = ToolResultEvent["content"][number];

  /** The picture in fewer pixels when it reads the same, or the part as it is. */
  async function fitted(part: Part, event: ToolResultEvent, ctx: ExtensionContext): Promise<Part> {
    if (part.type !== "image") return part;
    const smaller = await workerFor(ctx).fitImage(part.data, {
      path: stringField(event.input, "path"),
      toolCallId: event.toolCallId,
      inputPrice: inputPrice(ctx.model),
      model: stringField(ctx.model, "id"),
    });
    return smaller ? { ...part, data: smaller.data, mimeType: smaller.mime } : part;
  }

  const stats = {
    description: "Show the tokens and cost Oracle Vector Agent saved, in this session and in total",
    handler: async (_args: string, ctx: ExtensionContext) => {
      try {
        ctx.ui.notify(savingsText(await workerFor(ctx).savings()), "info");
      } catch (error) {
        ctx.ui.notify(`Oracle Vector Agent is unavailable: ${String(error)}`, "warning");
      }
    },
  };
  pi.registerCommand("ova-stats", stats);
  pi.registerCommand("oracle-vector-agent", stats);
}
