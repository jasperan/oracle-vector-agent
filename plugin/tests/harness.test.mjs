// Adapter tests: drive each plugin's own hooks as its harness would.
//
//   ORACLE_VECTOR_AGENT_DSN=user/password@host:port/service npm test
//
// Tests that need Oracle are skipped without a DSN.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, writeFileSync, chmodSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { VectorAgentWorker, worthShaping } from "../shared/worker.ts";

const oracle = { skip: !process.env.ORACLE_VECTOR_AGENT_DSN };
const fixture = (name) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8");
const textOf = (content) => content.filter((part) => part.type === "text").map((part) => part.text).join("\n");
const refIn = (text) => text.match(/local:\/\/\d+\.log:\d+-\d+/)?.[0];

/** Run a test body against a stand-in for the Python worker. */
async function withWorkerScript(script, body, timeoutMs = 5000) {
  const folder = mkdtempSync(join(tmpdir(), "ova-worker-"));
  const python = join(folder, "python");
  writeFileSync(python, `#!${process.execPath}\n${script}`);
  chmodSync(python, 0o755);
  const before = process.env.ORACLE_VECTOR_AGENT_PYTHON;
  process.env.ORACLE_VECTOR_AGENT_PYTHON = python;
  const worker = new VectorAgentWorker({ sessionId: "stub", timeoutMs });
  try {
    await body(worker);
  } finally {
    worker.close();
    if (before === undefined) delete process.env.ORACLE_VECTOR_AGENT_PYTHON;
    else process.env.ORACLE_VECTOR_AGENT_PYTHON = before;
    rmSync(folder, { recursive: true, force: true });
  }
}

const long = { tool: "bash", text: fixture("app.log") };

test("small results skip the worker", () => {
  assert.equal(worthShaping("x".repeat(799)), false);
  assert.equal(worthShaping("x".repeat(3999)), false);
  assert.equal(worthShaping("x".repeat(4000)), true);
  assert.equal(worthShaping("a line of forty characters is right here\n".repeat(20)), true);
});

test("a worker that never becomes ready times out", async () => {
  await withWorkerScript(
    "setInterval(() => {}, 1000);",
    async (worker) => {
      const started = Date.now();
      assert.equal(await worker.shape(long), undefined);
      assert.ok(Date.now() - started < 2000);
    },
    300,
  );
});

test("a worker that dies mid-request keeps the original output", async () => {
  const script = `console.log('{"event":"ready"}'); process.stdin.destroy(); setTimeout(() => process.exit(1), 100);`;
  await withWorkerScript(script, async (worker) => {
    const results = await Promise.all([1, 2, 3].map(() => worker.shape({ ...long, text: "y\n".repeat(200_000) })));
    assert.deepEqual(results, [undefined, undefined, undefined]);
  });
});

test("noise and split frames on stdout are handled", async () => {
  const script = `
    process.stdout.write('installed 3 packages\\n{"event":');
    setTimeout(() => process.stdout.write('"ready"}\\n'), 50);
    process.stdin.on("data", (line) => {
      const id = JSON.parse(line).id;
      process.stdout.write(JSON.stringify({ id, ok: true, result: { text: "a\\u2028b", steps: ["window"] } }) + "\\n");
    });`;
  await withWorkerScript(script, async (worker) => {
    assert.equal((await worker.shape(long)).text, "a\u2028b");
  });
});

test("pi: shapes test output and resolves references", oracle, async () => {
  const handlers = new Map();
  const { default: extension } = await import("../pi/extension.ts");
  extension({ on: (event, handler) => handlers.set(event, handler), registerCommand: () => {} });
  const ctx = {
    hasUI: false,
    sessionManager: {
      getSessionId: () => "pi-test",
      buildContextEntries: () => [
        { type: "message", message: { role: "user", content: "Run the test suite and tell me what failed." } },
      ],
    },
  };
  const call = (toolName, input, text) => ({ toolName, toolCallId: "call-1", input, content: [{ type: "text", text }] });
  await handlers.get("session_start")({}, ctx);
  const output = fixture("pytest.out");
  const patch = await handlers.get("tool_result")(call("bash", { command: "pytest -q" }, output), ctx);
  const shaped = textOf(patch.content);
  assert.match(shaped, /FAILED tests\/test_auth\.py::test_token_refresh/);
  assert.doesNotMatch(shaped, /tests\/a\.py::test_40 PASSED/);
  assert.ok(shaped.length < output.length * 0.5);

  const read = (path) => handlers.get("tool_result")(call("read", { path }, "File not found"), ctx);
  const recalled = await read(refIn(shaped));
  assert.equal(recalled.isError, false);
  assert.match(textOf(recalled.content), /tests\/a\.py::test_40 PASSED/);
  assert.equal((await read("local://999999999.log")).isError, true);

  const small = await handlers.get("tool_result")(call("read", { path: "package.json" }, '{\n  "a": 1\n}'), ctx);
  assert.equal(small, undefined);
  handlers.get("session_shutdown")({}, ctx);
});

test("OpenCode: shapes per session and materializes references", oracle, async () => {
  const hooks = new Map();
  const hook = async (name, callback) => hooks.set(name, callback);
  const plugin = await import("../../index.ts");
  await plugin.default.setup({ session: { hook }, tool: { hook } });
  hooks.get("context")({
    sessionID: "oc-test",
    messages: [{ role: "user", content: [{ type: "text", text: "Why did token refresh fail in app.log?" }] }],
  });
  hooks.get("context")({
    sessionID: "oc-other",
    messages: [{ role: "user", content: [{ type: "text", text: "Change the button color" }] }],
  });
  const text = fixture("app.log");
  const event = {
    tool: "shell",
    status: "completed",
    sessionID: "oc-test",
    id: "call-1",
    input: { command: "cat app.log" },
    result: { content: [{ type: "text", text }], output: { exit: 0, output: text } },
  };
  await hooks.get("execute.after")(event);
  const shaped = textOf(event.result.content);
  assert.match(shaped, /401 unauthorized/);
  assert.ok(shaped.length < text.length * 0.2);
  assert.equal(event.result.output.output, shaped);

  const read = { tool: "read", sessionID: "oc-test", input: { path: refIn(shaped) } };
  await hooks.get("execute.before")(read);
  const file = read.input.path;
  assert.equal(readFileSync(file, "utf8"), text);
  const after = { ...read, status: "completed", result: { content: [{ type: "text", text: `Read ${file}` }] } };
  await hooks.get("execute.after")(after);
  assert.equal(textOf(after.result.content), `Read ${refIn(shaped)}`);
  assert.equal(existsSync(file), false);
  (await import("../opencode/index.ts")).shutdown();
});

test("Cline: shapes each entry of a batched result", oracle, async () => {
  const { default: plugin } = await import("../cline/index.ts");
  let recall;
  let dispose;
  plugin.setup({ registerTool: (tool) => (recall = tool) }, { onDispose: (cleanup) => (dispose = cleanup) });
  const context = {
    snapshot: { messages: [{ role: "user", content: [{ type: "text", text: "why does token refresh fail" }] }] },
    tool: { name: "run_commands" },
    toolCall: { toolCallId: "c1" },
    input: { commands: ["cat app.log", "echo hi", "pytest"] },
    result: {
      output: [
        { query: "cat app.log", result: fixture("app.log"), success: true },
        { query: "echo hi", result: "hi", success: true },
        { query: "pytest", result: "", error: fixture("pytest.out"), success: false },
      ],
    },
  };
  // The first call may meet a cold worker; Cline then keeps the original.
  let answer;
  for (let attempt = 0; attempt < 5 && !answer; attempt += 1) answer = await plugin.hooks.afterTool(context);
  const [log, echo, tests] = answer.result.output;
  assert.match(log.result, /401 unauthorized/);
  assert.match(log.result, /call the read_artifact tool with ref "local:\/\/\d+\.log:START-END"/);
  assert.deepEqual(echo, context.result.output[1]);
  assert.match(tests.error, /FAILED tests\/test_auth\.py::test_token_refresh/);
  assert.match(await recall.execute({ ref: refIn(log.result) }), /401 unauthorized/);
  dispose();
});
