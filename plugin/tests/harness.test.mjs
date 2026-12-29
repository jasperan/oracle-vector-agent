// Adapter tests: drive each plugin's own hooks as its harness would.
//
//   ORACLE_VECTOR_AGENT_DSN=user/password@host:port/service npm test
//
// Tests that need Oracle are skipped without a DSN.
import test from "node:test";
import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { VectorAgentWorker, inputPrice, isCheck, isExcluded, savingsText, worthShaping } from "../shared/worker.ts";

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

test("checks reach the worker however short their output is", () => {
  for (const command of ["pytest", "cd api && uv run pytest -q", "npm run test:unit", "npx tsc --noEmit", "go vet ./..."]) {
    assert.ok(isCheck(command), command);
    assert.ok(worthShaping("ok", command), command);
  }
  for (const command of ["cat pytest.out", "npm install", "git status", undefined]) assert.ok(!isCheck(command), command);
});

/** Load the Claude Code mod and run one tool call through it. */
async function claudeCall(event, result, { messages = [], reply = { text: "NOTE" } } = {}) {
  const hooks = new Map();
  const { register } = await import("../claude/hooks/register.js");
  register((name, matcher, hook) => hooks.set(name, hook ?? matcher));
  const sent = [];
  const $ = {
    session: { cwd: async () => "/work", messages: async () => messages, model: async () => "claude-opus-5-6" },
    process: {
      run: async (_argv, options) => {
        sent.push(JSON.parse(options.stdin));
        return { stdout: JSON.stringify(reply), exitCode: 0 };
      },
    },
  };
  const answer = await hooks.get("tool.call")($, { tool_use_id: "t1", ...event }, async () => result);
  return { answer, sent };
}

const claudeBash = (command, stdout, messages) =>
  claudeCall({ tool: "Bash", command, description: "Run the tests" }, { result: { stdout, stderr: "" } }, { messages });

test("Claude Code: shapes MCP results and keeps their other blocks", async () => {
  const event = { tool: "mcp__github__get_file_contents", path: "src/a.py" };
  const picture = { type: "image", source: {} };
  const text = "x\n".repeat(1000);
  const { answer, sent } = await claudeCall(event, { result: [{ type: "text", text }, picture] });
  assert.deepEqual(answer.result, [picture, { type: "text", text: "NOTE" }]);
  assert.deepEqual([sent[0].input.tool, sent[0].input.command, sent[0].input.path], ["mcp", event.tool, "src/a.py"]);
  assert.equal((await claudeCall(event, { result: text })).answer.result, "NOTE");
  // An error, a picture alone, and what the agent just recalled stay as they are.
  const recall = { tool: "mcp__oracle-vector-agent__read_artifact" };
  for (const [call, result] of [[event, { isError: true, text, result: text }], [event, { result: [picture] }], [recall, { result: text }]]) {
    const { answer, sent } = await claudeCall(call, result);
    assert.equal(answer, result);
    assert.equal(sent.length, 0);
  }
});

test("Claude Code: opens documents that it would send as pictures or not at all", async () => {
  const pdf = { result: { type: "pdf", file: { base64: "" } } };
  const { answer, sent } = await claudeCall({ tool: "Read", file_path: "/a.PDF" }, pdf);
  assert.equal(answer.result.type, "text");
  assert.equal(answer.result.file.content, "NOTE");
  assert.equal(sent[0].input.text, "");
  const refused = { isError: true, text: "This tool cannot read binary files." };
  assert.equal((await claudeCall({ tool: "Read", file_path: "/a.docx" }, refused)).answer.result.file.content, "NOTE");
  const notebook = (size) => ({ text: "c".repeat(size), result: { type: "notebook", file: { cells: [] } } });
  assert.equal((await claudeCall({ tool: "Read", file_path: "/a.ipynb" }, notebook(9000))).answer.result.file.content, "NOTE");
  // The agent asked for certain pages, the notebook is short, or the engine could not open it.
  for (const [event, result, reply] of [
    [{ file_path: "/a.pdf", pages: "3" }, pdf],
    [{ file_path: "/a.ipynb" }, notebook(900)],
    [{ file_path: "/a.ipynb" }, { result: { type: "notebook" } }],
    [{ file_path: "/exceeds/a.pdf" }, { isError: true, text: "Permission to read /exceeds/a.pdf has been denied." }],
    [{ file_path: "/scan.pdf" }, pdf, { text: null }],
  ]) {
    assert.equal((await claudeCall({ tool: "Read", ...event }, result, reply && { reply })).answer, result);
  }
});

test("Claude Code: replaces a picture only with one that fits", async () => {
  const shot = { result: { type: "image", file: { base64: "big", type: "image/png", dimensions: { displayWidth: 2569, displayHeight: 1456 } } } };
  const event = { tool: "Read", file_path: "/shot.png" };
  const reply = { data: "small", mime: "image/png", width: 1456, height: 825 };
  const { answer, sent } = await claudeCall(event, shot, { reply });
  assert.equal(sent[0].model, "claude-opus-5-6");
  assert.equal(answer.result.file.base64, "small");
  assert.deepEqual(answer.result.file.dimensions, { displayWidth: 1456, displayHeight: 825 });
  assert.equal((await claudeCall(event, shot, { reply: null })).answer, shot);
});

test("the launcher answers a picture request", oracle, () => {
  // One gray pixel is nothing to shrink; the answer is `null`, and not a usage error.
  const data = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNoAAAAggCBd81ytgAAAABJRU5ErkJggg==";
  const run = spawnSync(fileURLToPath(new URL("../bin/oracle-vector-agent", import.meta.url)), ["image-json"], {
    input: JSON.stringify({ data, path: "a.png", tool_call_id: "t", session_id: "launcher", model: "claude-opus-5-6" }),
    encoding: "utf8",
  });
  assert.equal(run.stdout.trim(), "null", run.stderr);
});

test("Claude Code: sends short checks with the agent's latest message", async () => {
  const messages = [
    { role: "user", text: "fix it" },
    { role: "assistant", text: "Now the token test.", toolUses: [] },
    { role: "user", text: "", toolResults: [{}] },
    { role: "assistant", text: "", toolUses: [{}] },
  ];
  const { answer, sent } = await claudeBash("pytest -q", "3 passed", messages);
  assert.equal(answer.result.stdout, "NOTE");
  assert.deepEqual(
    [sent[0].said, sent[0].input.cwd, sent[0].input.purpose],
    ["Now the token test.", "/work", "Run the tests"],
  );
  assert.equal((await claudeBash("echo hi", "hi", messages)).sent.length, 0);
  // Something was cut above, so a short read may show the omitted lines.
  assert.equal((await claudeBash("sed -n 9,12p a.py", "x = 1", messages)).sent.length, 1);
});

test("savings compare this session with all time", () => {
  const total = { sessions: 21, saved_tokens: 1234567, reduction: 0.805, saved_usd: 3.7 };
  const session = { sessions: 1, saved_tokens: 18337, reduction: 0.78, saved_usd: 0.0551 };
  assert.match(savingsText({ session, total }), /This session: 18,337 .* 78% .*\$0\.0551\nAll time: .* in 21 sessions$/);
});

test("only a real model price is used", () => {
  assert.equal(inputPrice({ cost: { input: 0.14 } }), 0.14);
  assert.equal(inputPrice({ cost: { input: 0 } }), 0);
  assert.equal(inputPrice({ cost: { input: -1000000 } }), undefined);
  assert.equal(inputPrice(undefined), undefined);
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

/** Load the dsh plugin; returns its two listeners and what unloading it does. */
async function dshPlugin(cwd = process.cwd()) {
  const listeners = {};
  let unload;
  const { apply } = await import("../dsh/index.ts");
  apply({
    on: (name, listener) => (listeners[name] = listener),
    effect: (setup) => (unload = setup()),
    workingDirectory: { get: () => cwd },
  });
  const said = (kind, text) => ({ role: "user", source: { kind }, content: [{ type: "text", text }] });
  const session = {
    header: { id: "dsh-test" },
    deriveMessages: () => [said("user", "Why was ada signed out?"), said("skills", "Change the button color")],
    requestHeader: () => ({ config: { model: "deepseek-flash" } }),
  };
  const call = (name, input) => ({ callId: "call-1", name, arguments: input, agent: { session } });
  const accept = async () => ({ kind: "accept" });
  return {
    unload,
    call,
    after: (exec, text, value, next = accept) =>
      listeners["tools/post-execute"](exec, { isError: false, content: [{ type: "text", text }], value }, next),
    read: (file_path) => listeners["tools/execute"](call("read", { file_path }), async () => "dsh reads it"),
  };
}

test("DeepSeek Harness: shapes the whole output and keeps the exit code", oracle, async () => {
  const dsh = await dshPlugin();
  const log = fixture("app.log");
  const folder = mkdtempSync(join(tmpdir(), "ova-dsh-"));
  const spillPath = join(folder, "stdout.txt");
  writeFileSync(spillPath, log);
  const tail = log.slice(-500);
  const value = { cwd: process.cwd(), stdout: { text: tail, truncated: true, spillPath }, stderr: { text: "", truncated: false } };
  const shown = `${tail}\n[output truncated; full output: ${spillPath}]\n[exit code: 3]`;
  const decision = await dsh.after(dsh.call("bash", { command: "cat app.log; exit 3" }), shown, value);
  const shaped = textOf(decision.content);
  assert.match(shaped, /401 unauthorized/);
  assert.match(shaped, /Full output: local:\/\/\d+\.log:\d+-\d+\n\[exit code: 3\]$/);

  const [id] = refIn(shaped).split(":").slice(0, 2).join(":").match(/local:\/\/\d+\.log/);
  const recalled = await dsh.read(`${id}:91-92`);
  assert.equal(recalled.value.path, id);
  assert.match(recalled.value.lines[0].text, /401 unauthorized/);
  assert.equal(recalled.value.lines[0].number, 91);
  assert.equal((await dsh.read("local://999999999.log")).isError, true);
  assert.equal(await dsh.read("app.log"), "dsh reads it");
  dsh.unload();
  rmSync(folder, { recursive: true, force: true });
});

test("DeepSeek Harness: leaves alone what is not for the model or was refused", async () => {
  const script = `
    console.log('{"event":"ready"}');
    require("node:readline").createInterface({ input: process.stdin }).on("line", (line) =>
      console.log(JSON.stringify({ id: JSON.parse(line).id, ok: true, result: { text: "SHORT", steps: ["window"] } })));`;
  await withWorkerScript(script, async () => {
    const dsh = await dshPlugin();
    const log = fixture("app.log");
    const bash = dsh.call("bash", { command: "cat app.log" });
    assert.equal(textOf((await dsh.after(bash, log)).content), "SHORT");
    assert.equal((await dsh.after({ ...bash, parent: {} }, log)).content, undefined);
    assert.equal((await dsh.after(dsh.call("web_fetch", {}), log)).content, undefined);
    const refused = { kind: "block", feedback: [] };
    assert.equal(await dsh.after(bash, log, undefined, async () => refused), refused);
    dsh.unload();
  });
});

/** Load the Capy hooks as Capy does: it supplies the SDK. */
async function capyHooks(home) {
  const folder = mkdtempSync(join(tmpdir(), "ova-capy-"));
  const sdk = join(folder, "node_modules/@capy/plugin-sdk");
  mkdirSync(sdk, { recursive: true });
  writeFileSync(join(sdk, "package.json"), '{"type":"module","exports":"./index.js"}');
  writeFileSync(join(sdk, "index.js"), "export const definePlugin = (plugin) => plugin;");
  writeFileSync(join(folder, "hooks.ts"), readFileSync(new URL("../capy/hooks.ts", import.meta.url)));
  const before = process.env.ORACLE_VECTOR_AGENT_HOME;
  process.env.ORACLE_VECTOR_AGENT_HOME = home;
  const { default: plugin } = await import(join(folder, "hooks.ts"));
  if (before === undefined) delete process.env.ORACLE_VECTOR_AGENT_HOME;
  else process.env.ORACLE_VECTOR_AGENT_HOME = before;
  rmSync(folder, { recursive: true, force: true });
  const [hook] = plugin.hooks.beforeTool;
  return (command) => hook.run({ tool: "bash", input: { command } }, { rootThreadId: "capy-test" })?.input.command;
}

/** A home directory with the launcher in it, as `up` leaves it. */
function launcherHome() {
  const home = mkdtempSync(join(tmpdir(), "ova-home-"));
  mkdirSync(join(home, "bin"));
  symlinkSync(fileURLToPath(new URL("../bin/oracle-vector-agent", import.meta.url)), join(home, "bin/oracle-vector-agent"));
  return home;
}

test("Capy: leaves commands alone that change the shell, or without the engine", async () => {
  const home = launcherHome();
  const rewrite = await capyHooks(home);
  for (const command of ["export A=1 && make", "source .venv/bin/activate", ". ./env", "A=1", "make; set -e", "nohup serve &", `${home}/bin/oracle-vector-agent read local://1.log:1-9`]) {
    assert.equal(rewrite(command), undefined, command);
  }
  for (const command of ["cd api && pytest", "A=1 make", "git add .", "ls ."]) assert.ok(rewrite(command), command);
  assert.equal((await capyHooks("/nonexistent"))("make"), undefined);
  rmSync(home, { recursive: true, force: true });
});

test("Capy: a changed command prints shaped output and keeps its effects", oracle, async () => {
  const home = launcherHome();
  const rewrite = await capyHooks(home);
  const log = fileURLToPath(new URL("fixtures/app.log", import.meta.url));
  const command = rewrite(`cd /usr; echo 'it'"'"'s'; cat ${log}; exit 3`);
  const shell = (script) =>
    spawnSync("bash", ["-c", script], { encoding: "utf8", env: { ...process.env, ORACLE_VECTOR_AGENT_HOME: home } });
  const { stdout } = shell(`${command}\necho "code $? in $PWD"`);
  assert.match(stdout, /401 unauthorized/);
  assert.match(stdout, /code 3 in \/usr\n$/);
  assert.ok(stdout.length < fixture("app.log").length * 0.4);
  const [, reader, id] = stdout.match(/run: (\S+ read) (local:\/\/\d+\.log):START-END/);
  assert.match(shell(`${reader} ${id}:1-1`).stdout, /^it's/);
  rmSync(home, { recursive: true, force: true });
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

/** Load the omp extension with a session that answers like omp's. */
async function ompSession(prompt, cwd = process.cwd()) {
  const handlers = new Map();
  const { default: extension } = await import("../omp/extension.ts");
  const commands = new Map();
  const entries = [];
  const shown = [];
  extension({
    on: (event, handler) => handlers.set(event, handler),
    registerCommand: (name, { handler }) => commands.set(name, handler),
    appendEntry: (type, data) => entries.push([type, data]),
  });
  const folder = mkdtempSync(join(tmpdir(), "ova-omp-"));
  let next = 0;
  const pathOf = (id) => join(folder, `${id}.log`);
  const save = async (text) => {
    writeFileSync(pathOf(next), text);
    return String(next++);
  };
  const user = (content, attribution) => ({ type: "message", message: { role: "user", content, attribution } });
  const assistant = { type: "message", message: { role: "assistant", content: [{ type: "text", text: "Checking ada." }] } };
  const ctx = {
    cwd,
    hasUI: true,
    ui: { notify: (text) => shown.push(text), setStatus: () => assert.fail("omp keeps its status bar to itself") },
    agent: { kind: "main" },
    model: { id: "claude-test", cost: { input: 0.14 } },
    sessionManager: {
      getSessionId: () => "omp-test",
      getBranch: () => [user(prompt, "user"), assistant, user("Background job finished: button colors", "agent")],
      saveArtifact: save,
      getArtifactPath: async (id) => pathOf(id),
    },
  };
  return {
    save,
    entries,
    shown,
    start: () => handlers.get("session_start")({}, ctx),
    command: (args, name = "oracle-vector-agent") => commands.get(name)(args, ctx),
    saved: (id) => readFileSync(pathOf(id), "utf8"),
    result: (toolName, input, text, extra = {}) =>
      handlers.get("tool_result")(
        { toolName, toolCallId: "call-1", input, content: [{ type: "text", text }], isError: false, ...extra },
        ctx,
      ),
    close: () => {
      handlers.get("session_shutdown")({}, ctx);
      rmSync(folder, { recursive: true, force: true });
    },
  };
}

const numbered = (text) => text.trimEnd().split("\n").map((line, index) => `${index + 1}|${line}`).join("\n");

test("omp: shapes shell output and keeps the exit code", oracle, async () => {
  const omp = await ompSession("Why was ada signed out?");
  const log = fixture("app.log");
  const patch = await omp.result("bash", { command: "cat app.log; exit 3" }, `${log}\n\n[exit code 3]`);
  const shaped = textOf(patch.content);
  assert.match(shaped, /401 unauthorized/);
  assert.match(shaped, /\[exit code 3\]\nFull output: local:\/\/0\.log$/);
  assert.ok(shaped.length < log.length * 0.2);
  assert.equal(omp.saved(0), log.trimEnd());
  omp.close();
});

test("omp: reads an MCP result whole although omp cut its long lines", oracle, async () => {
  const omp = await ompSession("Which service is down?");
  const rows = Array.from({ length: 60 }, (_, i) => ({ name: `service-${i}`, state: i === 40 ? "down" : "up", note: "words ".repeat(30) }));
  const text = JSON.stringify(rows, null, 2);
  // omp prints the text of an MCP result and then the same again as JSON, on one line.
  const whole = `${text}\n\`\`\`json\n${JSON.stringify({ content: text })}\n\`\`\``;
  const spill = await omp.save(whole);
  const clipped = whole.split("\n").map((line) => (line.length > 256 ? `${line.slice(0, 255)}…` : line)).join("\n");
  const details = { meta: { limits: { columnTruncated: { maxColumn: 256, unit: "bytes", artifactId: spill } } } };
  const notice = `[Some lines truncated to 256 bytes. Use local://${spill}.log:raw:9-9 to read line 9 whole]`;
  const patch = await omp.result("bash", { command: "mcp-ops list_services" }, `${clipped}\n${notice}`, { details });
  const shaped = textOf(patch.content);
  assert.match(shaped, /\(60 rows\)/);
  assert.match(shaped, /service-40\|down/);
  assert.match(shaped, /The same follows as JSON/);
  assert.ok(shaped.endsWith(`Full output: local://${spill}.log`));
  omp.close();
});

test("omp: reports savings net of what the model reads back", async () => {
  const folder = mkdtempSync(join(tmpdir(), "ova-requests-"));
  const seen = join(folder, "requests.jsonl");
  const script = `
    console.log('{"event":"ready"}');
    require("node:readline").createInterface({ input: process.stdin }).on("line", (line) => {
      require("node:fs").appendFileSync(${JSON.stringify(seen)}, line + "\\n");
      const result = { text: "short\\nFull output: local://1.log:1-9", steps: ["window"], artifact_ref: "local://1.log:1-9" };
      console.log(JSON.stringify({ id: JSON.parse(line).id, ok: true, result }));
    });`;
  await withWorkerScript(script, async () => {
    const omp = await ompSession("Why was ada signed out?");
    const log = fixture("app.log");
    const spill = await omp.save(log);
    const details = { meta: { truncation: { artifactId: spill } } };
    const recall = (id) =>
      omp.result("read", { path: `local://${id}.log` }, "1|abc", {
        details: { readTarget: { path: `local://${id}.log`, sel: "40-52" } },
      });
    await recall(spill); // Not shaped yet, so not a recall.
    assert.ok(await omp.result("bash", { command: "serve" }, log.slice(0, 3000), { details }));
    await recall(spill);
    await recall("77"); // Another tool's spill file.
    // Opening lines of the file again says which ones were missed.
    await omp.result("read", { path: "app.log:40-52" }, "40|abc", {
      details: { readTarget: { path: "app.log", sel: "40-52" } },
    });
    await omp.result("bash", { command: "cat app.log" }, log);
    const requests = readFileSync(seen, "utf8").trim().split("\n").map((line) => JSON.parse(line));
    assert.deepEqual(requests.map((request) => request.op), ["shape", "record_recall", "reopened", "shape"]);
    const [cut, recalled, reopened, whole] = requests;
    assert.deepEqual([reopened.input, reopened.session_id], [{ tool: "read", text: "40|abc", path: "app.log" }, "omp-test"]);
    assert.deepEqual([cut.input.shown_chars, cut.input_price, cut.model], [3000, 0.14, "claude-test"]);
    assert.deepEqual(cut.messages.at(-1), { role: "assistant", content: "Checking ada." });
    // The engine knows its own artifact, not omp's file.
    assert.equal(recalled.ref, "local://1.log:40-52");
    assert.deepEqual([recalled.chars, recalled.session_id, recalled.input_price], [5, "omp-test", 0.14]);
    assert.equal(recalled.model, "claude-test");
    assert.equal(whole.input.shown_chars, undefined);
    omp.close();
  });
  rmSync(folder, { recursive: true, force: true });
});

/** A worker that reports one database operation while it shapes. */
const operating = (records) => `
  console.log('{"event":"ready","after_hours":${records}}');
  require("node:readline").createInterface({ input: process.stdin }).on("line", (line) => {
    const { id, op } = JSON.parse(line);
    const frame = (value) => console.log(JSON.stringify(value));
    const savings = { sessions: 1, in_tokens: 1000, saved_tokens: 800, reduction: 0.8, saved_usd: 0.1 };
    if (op === "savings") return frame({ id, ok: true, result: { session: savings, total: savings } });
    const operation = { event: "operation", request: id, id: "00112233aabbccdd", action: "rerank" };
    frame({ ...operation, phase: "running" });
    frame({ ...operation, phase: "success" });
    const text = "short\\nFull output: local://1.log:1-9";
    frame({ id, ok: true, result: { text, steps: ["window"], artifact_ref: "local://1.log:1-9", in_tokens: 1000, out_tokens: 50 } });
  });`;

test("omp: describes database activity for After Hours, without any content", async () => {
  await withWorkerScript(operating(true), async () => {
    const omp = await ompSession("Why was ada signed out?");
    const log = fixture("app.log").trimEnd();
    await omp.result("bash", { command: "cat app.log" }, log);
    // omp had cut this one, so only part of it would have reached the model.
    const spill = await omp.save(log);
    const half = Math.round(log.length / 2);
    await omp.result("bash", { command: "serve" }, log.slice(0, half), { details: { meta: { truncation: { artifactId: spill } } } });
    await new Promise((done) => setTimeout(done, 200)); // Sizes follow the result; it does not wait for them.
    const operation = (phase) => ["after-hours:oracledb", { id: "00112233aabbccdd", action: "rerank", phase }];
    const size = (originalChars, originalTokens) => ["after-hours:vector-reduction", {
      session: "omp-test", reduction: 80, saved: 800, callId: "call-1", originalChars, originalTokens, savedTokens: originalTokens - 50,
    }];
    const sorted = [...omp.entries].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    assert.deepEqual(sorted, [
      operation("running"), operation("success"), operation("running"), operation("success"),
      size(log.length, 1000), size(half, 500),
    ]);
    omp.close();
  });
});

test("omp: shows the savings only when asked", async () => {
  await withWorkerScript(operating(false), async () => {
    const omp = await ompSession("Why was ada signed out?");
    omp.start();
    assert.ok(await omp.result("bash", { command: "cat app.log" }, fixture("app.log")));
    await new Promise((done) => setTimeout(done, 100));
    assert.deepEqual(omp.shown, []);
    await omp.command("", "ova-stats");
    assert.equal(omp.shown.length, 1);
    assert.match(omp.shown[0], /This session: 800 tokens saved, 80%.*\nAll time: 800 tokens saved/);
    omp.close();
  });
});

test("pi: shows the savings only when asked", async () => {
  await withWorkerScript(operating(false), async () => {
    const handlers = new Map();
    const commands = new Map();
    const shown = [];
    const { default: extension } = await import("../pi/extension.ts");
    extension({ on: (event, handler) => handlers.set(event, handler), registerCommand: (name, { handler }) => commands.set(name, handler) });
    const ctx = {
      hasUI: true,
      ui: { notify: (text) => shown.push(text), setStatus: () => assert.fail("pi keeps its status bar to itself") },
      sessionManager: { getSessionId: () => "pi-stats", buildContextEntries: () => [] },
    };
    handlers.get("session_start")({}, ctx);
    const content = [{ type: "text", text: fixture("app.log") }];
    assert.ok(await handlers.get("tool_result")({ toolName: "bash", toolCallId: "call-1", input: { command: "cat app.log" }, content }, ctx));
    await new Promise((done) => setTimeout(done, 100));
    assert.deepEqual(shown, []);
    await commands.get("ova-stats")("", ctx);
    assert.equal(shown.length, 1);
    assert.match(shown[0], /This session: 800 tokens saved, 80%/);
    handlers.get("session_shutdown")({}, ctx);
  });
});

test("omp: writes no session entries unless After Hours is on", async () => {
  await withWorkerScript(operating(false), async () => {
    const omp = await ompSession("Why was ada signed out?");
    assert.ok(await omp.result("bash", { command: "cat app.log" }, fixture("app.log")));
    await new Promise((done) => setTimeout(done, 100));
    assert.deepEqual(omp.entries, []);
    omp.close();
  });
});

test("omp: an excluded directory never reaches the worker", async () => {
  const folder = mkdtempSync(join(tmpdir(), "ova-exclude-"));
  mkdirSync(join(folder, "data", "run"), { recursive: true });
  mkdirSync(join(folder, "database"));
  symlinkSync(join(folder, "data"), join(folder, "link"));
  const before = process.env.ORACLE_VECTOR_AGENT_HOME;
  process.env.ORACLE_VECTOR_AGENT_HOME = folder;
  try {
    assert.equal(isExcluded(folder), false, "no config file");
    writeFileSync(join(folder, "config.json"), JSON.stringify({ exclude: [join(folder, "data")] }));
    const places = ["data", "data/run", "link/run", "database", "."].map((place) => isExcluded(join(folder, place)));
    assert.deepEqual(places, [true, true, true, false, false]);
    await withWorkerScript(`require("node:fs").writeFileSync(${JSON.stringify(join(folder, "started"))}, "");`, async () => {
      const omp = await ompSession("Why was ada signed out?", join(folder, "data", "run"));
      assert.equal(await omp.result("bash", { command: "cat app.log" }, fixture("app.log")), undefined);
      assert.equal(existsSync(join(folder, "started")), false);
      omp.close();
    });
  } finally {
    if (before === undefined) delete process.env.ORACLE_VECTOR_AGENT_HOME;
    else process.env.ORACLE_VECTOR_AGENT_HOME = before;
    rmSync(folder, { recursive: true, force: true });
  }
});

test("omp: off leaves results alone and sends nothing to the database", async () => {
  await withWorkerScript(operating(true), async () => {
    const omp = await ompSession("Why was ada signed out?");
    const run = () => omp.result("bash", { command: "cat app.log" }, fixture("app.log"));
    await omp.command("off");
    assert.equal(await run(), undefined);
    assert.deepEqual(omp.entries, []);
    await omp.command("on");
    assert.ok(await run());
    omp.close();
  });
});

test("omp: puts the comparison above output it leaves as it is", async () => {
  const script = `
    console.log('{"event":"ready"}');
    process.stdin.on("data", (line) => {
      const { id, op, input } = JSON.parse(line);
      const note = "[Compared: 1 → 0]";
      const result = op === "observe"
        ? { note: input.text.includes("full run") ? note : "" }
        : { text: note + "\\n" + input.text, steps: ["progress"], artifact_ref: null };
      console.log(JSON.stringify({ id, ok: true, result }));
    });`;
  await withWorkerScript(script, async () => {
    const omp = await ompSession("Fix the tests");
    const short = await omp.result("bash", { command: "pytest -q" }, "3 passed in 0.1s\n\n[took 2s]");
    assert.equal(textOf(short.content), "[Compared: 1 → 0]\n3 passed in 0.1s\n\n[took 2s]");
    const spill = await omp.save("full run");
    const details = { meta: { minimized: { artifactId: spill } } };
    const condensed = await omp.result("bash", { command: "pytest" }, "3 passed", { details });
    assert.equal(textOf(condensed.content), "[Compared: 1 → 0]\n3 passed");
    omp.close();
  });
});

test("omp: ranks the whole output when omp cut its middle", oracle, async () => {
  const omp = await ompSession("Why does token refresh fail?");
  const lines = Array.from({ length: 4000 }, (_, i) => `INFO request ${i} served`);
  lines[2000] = "ERROR token refresh failed: 401";
  const spill = await omp.save(lines.join("\n"));
  const notice = `[Showing lines 1-500 and 3501-4000 of 4000; 3,000 middle lines elided. Read local://${spill}.log for full output]`;
  const cut = [...lines.slice(0, 500), ...lines.slice(3500), "", notice].join("\n");
  const details = { meta: { truncation: { artifactId: spill } } };
  const shaped = textOf((await omp.result("bash", { command: "serve" }, cut, { details })).content);
  assert.match(shaped, /ERROR token refresh failed: 401/);
  assert.match(shaped, /lines \d+-\d+ omitted: [\d,]+ INFO/);
  assert.equal(shaped.match(/local:\/\//g).length, 1);
  assert.ok(shaped.endsWith(`Full output: local://${spill}.log`));
  omp.close();
});

test("omp: shapes a file read, keeping its edit tag and page notice", oracle, async () => {
  const omp = await ompSession("Why was ada signed out?");
  const log = fixture("app.log");
  const page = "[Showing lines 1-160 of 900. Use :161- to continue]";
  const text = `[app.log#0A1B]\n${numbered(log)}\n\n${page}`;
  const patch = await omp.result("read", { path: "app.log" }, text, { details: { readTarget: { path: "app.log" } } });
  const shaped = textOf(patch.content);
  assert.ok(shaped.startsWith("[app.log#0A1B]\n"));
  assert.match(shaped, /^ *91\| .*401 unauthorized/m);
  assert.ok(shaped.includes(`${page}\nFull output: local://0.log`));
  assert.equal(omp.saved(0), log.trimEnd());
  omp.close();
});

test("omp: leaves alone what must stay exact or is already condensed", async () => {
  // This worker would shorten anything it is asked about.
  const script = `
    console.log('{"event":"ready"}');
    process.stdin.on("data", (line) => {
      const id = JSON.parse(line).id;
      const result = { text: "short\\nFull output: local://1.log:1-9", steps: ["window"], artifact_ref: "local://1.log:1-9" };
      console.log(JSON.stringify({ id, ok: true, result }));
    });`;
  await withWorkerScript(script, async () => {
    const omp = await ompSession("Why was ada signed out?");
    const log = fixture("app.log");
    const read = (details, path = "app.log", text = numbered(log)) =>
      omp.result("read", { path }, text, { details: { readTarget: { path }, ...details } });
    const bash = (command, extra) => omp.result("bash", { command }, log, extra);
    assert.ok(await bash("cat app.log"));
    assert.ok(await read({}));

    assert.equal(await bash("cat app.log", { parentToolCallId: "eval-1" }), undefined);
    assert.equal(await bash("cat local://0.log"), undefined);
    assert.equal(await bash("pytest", { details: { meta: { minimized: { artifactId: "0" } } } }), undefined);
    assert.equal(await bash("serve", { details: { meta: { truncation: {} } } }), undefined);
    assert.equal(await read({ summary: { elidedLines: 90 } }), undefined);
    assert.equal(await read({ readTarget: { path: "app.log", sel: "1-160" } }), undefined);
    assert.equal(await read({}, "local://0.log"), undefined);
    assert.equal(await read({}, "app.log", log), undefined);
    assert.equal(await omp.result("grep", { pattern: "x" }, log), undefined);
    omp.close();
  });
});
