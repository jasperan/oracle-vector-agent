/**
 * Oracle Vector Agent plugin for the Cline CLI and SDK.
 *
 * `afterTool` replaces long tool output with its shaped version, and the
 * `read_artifact` tool returns the lines that were left out. When Oracle is
 * not available, tool results stay as they are.
 */

import { VectorAgentWorker, isRecord, numberField, stringField, type ToolResult } from "../shared/worker.ts";

const TOOLS: Record<string, string> = {
  run_commands: "bash",
  read_files: "read",
  search_codebase: "grep",
};
const CONTEXT_MESSAGES = 80;
// Cline abandons a hook after three seconds.
const HOOK_BUDGET_MS = 2500;
const MAX_RERANK_ITEMS = 24;

interface AfterToolContext {
  snapshot: { messages?: readonly unknown[] };
  tool: { name: string };
  toolCall: { toolCallId: string };
  input: unknown;
  result: { output: unknown; isError?: boolean; metadata?: Record<string, unknown> };
}

interface PluginApi {
  registerTool(tool: Record<string, unknown>): void;
}

interface SetupContext {
  onDispose?: (cleanup: () => void) => void;
}

let worker: VectorAgentWorker | undefined;

/** Match one entry of a batched result to the request that produced it. */
function describe(context: AfterToolContext, query: string, index: number, text: string): ToolResult {
  const tool = TOOLS[context.tool.name];
  const files = isRecord(context.input) && Array.isArray(context.input.files) ? context.input.files : [];
  const start = numberField(files[index], "start_line");
  return {
    tool,
    text,
    command: tool === "bash" ? query : undefined,
    path: tool === "read" ? (stringField(files[index], "path") ?? query) : undefined,
    tool_call_id: `${context.toolCall.toolCallId}:${index}`,
    first_line: start ?? 1,
    ranged: start !== undefined || numberField(files[index], "end_line") !== undefined,
  };
}

function withRecallHint(text: string, ref: string | null): string {
  if (!ref) return text;
  const base = ref.slice(0, ref.lastIndexOf(":"));
  return `${text}\nTo see omitted lines, call the read_artifact tool with ref "${base}:START-END".`;
}

async function afterTool(context: AfterToolContext): Promise<{ result: AfterToolContext["result"] } | undefined> {
  const { result, snapshot, tool } = context;
  if (!worker || !(tool.name in TOOLS) || !Array.isArray(result.output)) return undefined;
  const messages = snapshot.messages?.slice(-CONTEXT_MESSAGES);
  let changed = false;
  const shapeEntry = async (entry: unknown, index: number): Promise<unknown> => {
    if (!isRecord(entry) || !worker) return entry;
    // A failed command reports its output in `error`.
    const field = typeof entry.result === "string" && entry.result ? "result" : "error";
    const text = entry[field];
    if (typeof text !== "string") return entry;
    const outcome = await worker.shape(describe(context, String(entry.query ?? ""), index, text), { messages });
    if (!outcome) return entry;
    changed = true;
    return { ...entry, [field]: withRecallHint(outcome.text, outcome.artifact_ref) };
  };
  const output = await Promise.all(result.output.map(shapeEntry));
  return changed ? { result: { ...result, output } } : undefined;
}

export default {
  name: "oracle-vector-agent",
  manifest: { capabilities: ["hooks", "tools"] },
  hooks: { afterTool },
  setup(api: PluginApi, ctx: SetupContext): void {
    const current = new VectorAgentWorker({
      sessionId: `cline-${process.pid}-${Date.now()}`,
      timeoutMs: HOOK_BUDGET_MS,
      maxRerankItems: MAX_RERANK_ITEMS,
    });
    worker = current;
    current.warm();
    ctx.onDispose?.(() => current.close());
    api.registerTool({
      name: "read_artifact",
      description:
        "Read lines that oracle-vector-agent omitted from an earlier tool result. " +
        'Pass the reference from that result with a narrow line range, such as "local://000101.log:9-80".',
      inputSchema: {
        type: "object",
        properties: { ref: { type: "string", description: "local://<id>.log:START-END" } },
        required: ["ref"],
      },
      execute: async (input: unknown) => (await current.readArtifact(stringField(input, "ref") ?? "")).text,
    });
  },
};
