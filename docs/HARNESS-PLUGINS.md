# Coding agent integrations

One engine, eleven coding agents. Each adapter hands a finished tool result to the engine and gives the shaped text back to the model. How well that works depends on what each agent allows.

| Agent | Tested with | Where it hooks in | Tools shaped | Failed commands | Reads omitted lines with |
| --- | --- | --- | --- | --- | --- |
| Claude Code | 2.1.346 | mod, `tool.call` | Bash, Read, Grep, MCP tools | shaped | `read_artifact` tool |
| Codex CLI | 0.177.4 | `PostToolUse` hook | shell, MCP tools | shaped | `read_artifact` over MCP |
| Gemini CLI | 0.74.1 | `AfterTool` hook | shell, reads, search, MCP tools | shaped | `read_artifact` over MCP |
| Qwen Code | 0.31.0 | `PostToolUse` hook | shell, reads, search, MCP tools | not shaped | `read_artifact` over MCP |
| Cline CLI | 3.0.77 | plugin, `afterTool` | commands, reads, search | shaped | `read_artifact` tool |
| pi | 1.12.0 | extension, `tool_result` | bash, read, grep, find, ls | shaped | its own `read` |
| omp | 19.8.15 | extension, `tool_result` | bash, read, MCP tools | shaped | its own `read` |
| OpenCode | 2.0.18 | plugin, `execute.after` | shell, read, grep, glob | shaped | its own `read` |
| DeepSeek Harness | 0.4.0-rc.1 | plugin, `tools/post-execute` | bash, pwsh, read, grep, glob, MCP tools | shaped | its own `read` |
| Capy | not yet, see [below](#capy) | hook, `beforeTool` | bash | shaped | a shell command |
| Crush, other MCP clients | 0.94.1 | MCP proxy | tools of proxied MCP servers | shaped | `read_artifact` over MCP |

## Install

Set up the database first ([`prompt.md`](../prompt.md)), then:

```bash
scripts/install.sh            # every agent found on PATH
scripts/install.sh claude     # or name them
```

The script uses each agent's own plugin command and is safe to run again. Start a new session afterwards. To remove the integration, use the agent's plugin command, such as `claude plugin uninstall oracle-vector-agent@oracle-vector-agent`.

### MCP proxy

Put the proxy in front of a stdio MCP server to shape what it returns. It relays every other message unchanged and adds the `read_artifact` tool.

```json
{
  "mcp": {
    "docs": {
      "type": "stdio",
      "command": "/home/you/.oracle-vector-agent/bin/oracle-vector-agent",
      "args": ["mcp", "--", "npx", "-y", "some-mcp-server"]
    }
  }
}
```

Without `-- <command>`, `oracle-vector-agent mcp` serves `read_artifact` alone.

### Capy

Capy runs in the cloud and is set up in its settings, not by `scripts/install.sh`:

1. Install Oracle Vector Agent and its database on the machine, as in [`prompt.md`](../prompt.md). For cloud machines, put those commands in the project's `initialize` script and turn on snapshots, so the download happens once. Add a startup entry that runs `~/.oracle-vector-agent/bin/oracle-vector-agent up`.
2. In **Settings → MCP & plugins → Add your own → GitHub repository**, paste `https://github.com/jasperan/oracle-vector-agent/tree/main/plugin/capy`.
3. On your own computer, approve the hooks in **Settings → Devices**.

I have not run this inside Capy yet. The hooks follow [its documentation](https://docs.capy.ai/plugins/hooks), and the commands they produce were run in bash against a real database.

## What to know about each agent

- **Claude Code** needs 2.1.287 or later for mods. A shaped failing command keeps its `Exit code N` line but loses the error flag, because Claude Code only accepts a normal result as a replacement. Claude Code numbers every line of a read, so a shaped read starts with a note saying which numbers are the file's. PDF, Word, PowerPoint and Excel files arrive as text, also where Claude Code refuses to read them, and notebooks over 6,000 characters as an outline of their cells. Ask for `pages` of a PDF to see them as pictures. Screenshots get smaller [if they stay readable](FILTERS.md#pictures). What the agent recalls with `read_artifact` is never shaped again.
- **pi** shrinks pictures to 2,000 pixels itself. For recent Claude models the adapter goes further [if they stay readable](FILTERS.md#pictures). Office files arrive as text. Tools that other extensions add are left alone.
- **Codex CLI** runs plugin hooks only after you trust them in `/hooks`. Its hook event has no exit status, so a shaped failure shows the output but not the code. It has no output rewrite either: the replacement arrives as hook feedback, and the terminal shows `PostToolUse Blocked`.
- **Gemini CLI** has no output rewrite. The replacement arrives as a denied result, prefixed with `Tool result blocked:`, and the text says that nothing was blocked. Its `<untrusted_context>` markers are kept around the output.
- **Qwen Code** needs 0.30.5 or later. A command with a non-zero exit fires `PostToolUseFailure`, which cannot replace output, so failing test runs reach the model in full. The model finds `read_artifact` through Qwen's `tool_search`.
- **Cline** gives a hook three seconds. The adapter ranks at most 24 lines per result to stay inside that, and a result that arrives while the worker is still starting is left as it is. Cline copies the plugin when it installs, so run `scripts/install.sh cline` again after an update.
- **omp** (Oh My Pi) condenses some results itself: outlines of source and Markdown files, test-run summaries, capped `grep` and `glob`. The adapter leaves those alone and shapes long shell output and whole-file reads. When omp cuts the middle out of a long output, or the ends of its long lines, the adapter ranks the complete text (up to 4 MB), so a failure in the middle still shows, and JSON on one line can be read. omp may run the tools of an MCP server as shell commands, such as `mcp-github list_issues`; both forms are shaped. Pictures and documents stay as omp sends them. `local://` belongs to omp, so the original is also saved as an omp spill file and the reference points there; it works in every omp tool, even when the database is down. Results of tool calls made from `eval` code and output of background jobs are not shaped. Subagents share one worker.
- **DeepSeek Harness** installs plugins per profile. `scripts/install.sh dsh` adds it to every profile you have, or to `web` if there is none; run it again after you create another. When `dsh` cuts a long output, the adapter ranks the complete text from the file `dsh` saved (up to 4 MB). Its closing lines, such as `[exit code: 1]`, are kept. Results that go to a program instead of the model stay as they are, and so do PDF and Office files.
- **Capy** hooks can add to a result but not replace it, so the plugin changes the command instead: it runs through `oracle-vector-agent run`, which prints the output shaped and keeps the exit code and the directory the command ends in. The transcript shows the longer command. Nothing shows until the command ends; after 90 seconds, or when it is stopped, its output is passed on as it is. Commands that change the shell itself, such as `export` or `source`, are left alone, and so are Capy's `read` and MCP tools.
- **Crush** has a `PreToolUse` hook but nothing that runs after a tool. Rewriting its shell commands to pipe through the engine would change what its permission rules see, so built-in tools are left alone and only MCP servers are proxied.
- **Windows:** pi, omp, OpenCode, and Cline run natively. The others use a Unix socket; run them in WSL.

### What each agent tells the ranker

The ranker does better when it knows what the agent is doing, not only what you asked for. Test, build, and lint results are also compared with the run before, which needs the working directory.

| Agent | Your request | The agent's last message | Working directory |
| --- | --- | --- | --- |
| Claude Code, pi, omp | yes | yes | of the session |
| DeepSeek Harness | yes | yes | of the command or session |
| OpenCode, Cline | yes | yes | of the process |
| Capy | yes | no | of the command |
| Codex CLI, Gemini CLI, Qwen Code | yes | from the transcript | from the hook event |
| MCP proxy | no | no | none, so no comparison |

- **Gemini CLI and Qwen Code:** reading the last message from the transcript follows their documented formats and was not tested with the real binaries. If it fails, ranking uses your request alone.
- **Qwen Code:** output of failing commands cannot be replaced, so there is no comparison either.
- **omp:** its own test summaries stay as they are, with the comparison above them.

## How the adapters run

- **pi, omp, OpenCode, DeepSeek Harness, Cline** start one Python worker per process and talk to it over stdin and stdout ([`plugin/shared/worker.ts`](../plugin/shared/worker.ts)).
- **Claude Code, Codex, Gemini CLI, Qwen Code, Capy, and the MCP server** start a new process per event. Those processes need only the Python standard library ([`plugin/bridge/`](../plugin/bridge)) and share one daemon over a Unix socket in a directory only you can read. The first prompt starts it; it exits after 30 idle minutes.

Every adapter fails open. If the database is down, the worker crashes, or a request times out, the model gets the original result. The engine never drops a line before the original is stored.

## Configuration

`~/.oracle-vector-agent/config.json` is written by `up` and `setup`. Environment variables override it:

| Variable | Purpose |
| --- | --- |
| `ORACLE_VECTOR_AGENT_DSN` | `user/password@host:port/service` |
| `ORACLE_VECTOR_AGENT_USER`, `_PASSWORD`, `_HOST_DSN` | the same, in parts |
| `ORACLE_VECTOR_AGENT_RERANKER_MODEL` | another cross-encoder loaded in the schema |
| `ORACLE_VECTOR_AGENT_MAX_RERANK_ITEMS` | lines ranked per result (default 40; Cline 24) |
| `ORACLE_VECTOR_AGENT_ALPHA`, `_TEMPERATURE` | ranker weight and calibration |
| `ORACLE_VECTOR_AGENT_FULL_STACK=1` | remember your requests in Oracle Agent Memory, for [`ova recall`](../README.md#remember-what-you-asked-last-week); the first result takes longer |
| `ORACLE_VECTOR_AGENT_HOME`, `_CONFIG` | other locations for the home directory and config file |
| `ORACLE_VECTOR_AGENT_INPUT_PRICE` | USD per million input tokens for `stats`, where the agent does not report its model's price (default 1.00) |
| `ORACLE_VECTOR_AGENT_LEARN=0` | do not record which omitted lines the agent opens again |
| `ORACLE_VECTOR_AGENT_DEBUG=1` | print why a result was left alone |
| `ORACLE_VECTOR_AGENT_EXCLUDE` | directories, separated by `:`, whose tool output is never shortened and never stored |
| `ORACLE_VECTOR_AGENT_AFTER_HOURS=1` | omp: describe database activity in the session log, for [After Hours](#after-hours) |

Generic `ORACLE_USER`, `ORACLE_PASSWORD`, and `ORACLE_DSN` are ignored on purpose: a coding agent inherits your project's environment, and those often point at the project's own database.

### Leave directories alone

Tool output from an excluded directory, and everything below it, stays as it is and never reaches the database. Use it for private work, and for jobs that record what agents see, such as benchmarks and datasets:

```bash
oracle-vector-agent exclude ~/clients /tmp      # add; applies to new sessions
oracle-vector-agent exclude                     # list
oracle-vector-agent exclude --remove /tmp
```

### After Hours

[After Hours](https://github.com/jasperan/omp-agent-sim) draws omp agents at work, with every query, ranking, and save in Oracle. It reads them from omp's session log, where this plugin writes them when you ask for it:

```bash
oracle-vector-agent after-hours on     # or off; applies to new sessions
```

The entries hold random IDs, the kind and state of each operation, and sizes. SQL, commands, and output never go in, and the model does not see the entries.

## Verification

Each integration except Capy was driven end to end with the agent's real binary. Claude Code and omp ran against a real model; the others ran against a local mock model that asked for `cat app.log`, a failing test script, and a recall, and recorded what the agent sent back. In every case the text in the next model request was the shaped one, with the exceptions listed above.

The automated tests cover the same paths without the agents installed:

```bash
cd python && uv sync --extra dev
ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN='user/password@host:port/service' .venv/bin/python -m pytest -q
cd .. && ORACLE_VECTOR_AGENT_DSN='user/password@host:port/service' npm test
```

Without a DSN, the tests that need Oracle are skipped.
