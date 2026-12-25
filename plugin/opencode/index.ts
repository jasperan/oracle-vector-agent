/**
 * Oracle Vector Agent plugin for OpenCode v2.
 *
 * `execute.after` replaces long tool output with its shaped version, and
 * `execute.before` turns a read of a `local://` reference into a read of the
 * stored lines. When Oracle is not available, tool results stay as they are.
 */

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import {
  VectorAgentWorker,
  contentText,
  isArtifactRef,
  isRecord,
  numberField,
  stringField,
  type ToolResult,
} from "../shared/worker.ts";

const TOOLS: Record<string, string> = { shell: "bash", read: "read", grep: "grep", glob: "glob" };
const CONTEXT_MESSAGES = 80;
const MAX_SESSIONS = 32;

type Hook = (name: string, callback: (event: Record<string, unknown>) => Promise<void> | void) => Promise<unknown>;

interface PluginContext {
  session: { hook: Hook };
  tool: { hook: Hook };
}

let activeWorker: VectorAgentWorker | undefined;

export function shutdown(): void {
  activeWorker?.close();
  activeWorker = undefined;
}

function describe(event: Record<string, unknown>, tool: string, text: string): ToolResult {
  const offset = numberField(event.input, "offset");
  return {
    tool,
    text,
    command: tool === "bash" ? stringField(event.input, "command") : undefined,
    path: stringField(event.input, "path"),
    tool_call_id: stringField(event, "id"),
    first_line: offset ?? 1,
    ranged: offset !== undefined || numberField(event.input, "limit") !== undefined,
    purpose: stringField(event.input, "description"),
  };
}

function replaceText(result: Record<string, unknown>, change: (text: string) => string): void {
  const parts = Array.isArray(result.content) ? result.content : [];
  const media = parts.filter((part) => !(isRecord(part) && part.type === "text"));
  result.content = [{ type: "text", text: change(contentText(parts)) }, ...media];
  if (typeof result.output === "string") result.output = change(result.output);
  else if (isRecord(result.output) && typeof result.output.output === "string") {
    result.output.output = change(result.output.output);
  }
}

export default {
  id: "oracle-vector-agent",
  async setup(ctx: PluginContext): Promise<void> {
    const worker = new VectorAgentWorker({ sessionId: "opencode" });
    activeWorker = worker;
    worker.warm();

    // One plugin instance serves every session, subagents included.
    const conversations = new Map<string, unknown[]>();
    // Temporary file -> the reference it stands for.
    const materialized = new Map<string, string>();

    await ctx.session.hook("context", (event) => {
      const sessionId = stringField(event, "sessionID");
      if (!sessionId || !Array.isArray(event.messages)) return;
      conversations.delete(sessionId);
      conversations.set(sessionId, event.messages.slice(-CONTEXT_MESSAGES));
      if (conversations.size > MAX_SESSIONS) {
        const [oldest] = conversations.keys();
        conversations.delete(oldest);
      }
    });

    await ctx.tool.hook("execute.before", async (event) => {
      const path = stringField(event.input, "path");
      if (event.tool !== "read" || !isRecord(event.input) || !isArtifactRef(path)) return;
      try {
        const artifact = await worker.readArtifact(
          path,
          numberField(event.input, "offset"),
          numberField(event.input, "limit"),
        );
        // The read tool only knows the filesystem, so hand it a private file.
        const file = join(mkdtempSync(join(tmpdir(), "oracle-vector-agent-")), "artifact.log");
        writeFileSync(file, artifact.text, "utf8");
        materialized.set(file, path);
        event.input = { ...event.input, path: file, offset: 1, limit: artifact.text.split("\n").length };
      } catch {
        // The read then fails on the unknown path and reports that itself.
      }
    });

    await ctx.tool.hook("execute.after", async (event) => {
      const path = stringField(event.input, "path");
      if (event.tool === "read" && path) {
        // Some releases report the input from before the hook changed it.
        const found = [...materialized].find(([file, ref]) => file === path || ref === path);
        if (found) {
          const [file, ref] = found;
          materialized.delete(file);
          rmSync(dirname(file), { recursive: true, force: true });
          if (isRecord(event.result)) replaceText(event.result, (text) => text.replaceAll(file, ref));
          return;
        }
      }
      const tool = TOOLS[String(event.tool)];
      if (!tool || event.status !== "completed" || !isRecord(event.result)) return;
      const sessionId = stringField(event, "sessionID") ?? "opencode";
      const outcome = await worker.shape(describe(event, tool, contentText(event.result.content)), {
        sessionId,
        messages: conversations.get(sessionId),
      });
      if (outcome) replaceText(event.result, () => outcome.text);
    });
  },
};
