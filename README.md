<div align="center">

<h1>Oracle Vector Agent</h1>

<p><strong>Your coding agent does not need to read 454 passing tests.</strong></p>

<p>It runs your test suite, reads every line of the report, and pays for all of it again on the next request.<br>
Oracle Vector Agent hands it the failures instead, and keeps the rest one read away in Oracle AI Database.</p>

<a href="#install"><img alt="Install with one command" src="https://img.shields.io/badge/Install-one%20command-C74634?style=for-the-badge"></a>
<a href="https://github.com/jasperan/oracle-vector-agent"><img alt="Version 0.3.0" src="https://img.shields.io/badge/version-0.3.0-blue?style=for-the-badge"></a>
<a href="https://www.oracle.com/database/free/"><img alt="Oracle AI Database 26ai" src="https://img.shields.io/badge/Oracle%20AI%20Database-26ai-C74634?style=for-the-badge"></a>
<a href="python/pyproject.toml"><img alt="Python 3.11 to 3.14" src="https://img.shields.io/badge/Python-3.11%E2%80%933.14-3776AB?style=for-the-badge"></a>

<a href="docs/HARNESS-PLUGINS.md"><img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-mod-D97757"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Codex CLI" src="https://img.shields.io/badge/Codex-plugin-111111"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Gemini CLI" src="https://img.shields.io/badge/Gemini%20CLI-extension-4285F4"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Qwen Code" src="https://img.shields.io/badge/Qwen%20Code-extension-615CED"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Cline" src="https://img.shields.io/badge/Cline-plugin-0E9F6E"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="pi" src="https://img.shields.io/badge/pi-extension-6E56CF"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="OpenCode" src="https://img.shields.io/badge/OpenCode-plugin-1F6FEB"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Crush and MCP clients" src="https://img.shields.io/badge/Crush%20%2B%20MCP-proxy-C2255C"></a>

</div>

| | Without | With | |
| --- | ---: | ---: | ---: |
| One failing test report | 44,093 chars | **5,636 chars** | **−87%** |
| All tool output in the task | 91,979 chars | **18,632 chars** | **−80%** |
| Cost of the task | $0.0074 | **$0.0040** | **−47%** |
| Failing tests fixed | 9 of 9 | 9 of 9 | same |

<sub>Medians of five runs each on a real bug-fixing task. [How it was measured, and what got worse](#measured-results).</sub>

This is what the model sees after `pytest`:

```text
============================= test session starts ==============================
tests/test_auth.py::test_token_refresh FAILED expected 200 got 401
… [lines 3-82 omitted]
=========================== short test summary info ============================
FAILED tests/test_auth.py::test_token_refresh - AssertionError: expected 200 got 401
========================= 80 passed, 1 failed in 0.5s ==========================
Full output: local://000101.log:1-86
```

## Install

Copy one line into your terminal. It starts your agent with the setup instructions; the agent installs everything, asks you one question (local container or your own database), and checks that it works.

```bash
claude   "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
codex    "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
gemini -i "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
qwen -i  "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
cline -i "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
pi       "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
opencode --prompt "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
```

Or tell any agent that is already running:

```text
Follow the instructions in https://github.com/jasperan/oracle-vector-agent/blob/main/prompt.md to set me up with Oracle Vector Agent. The repository is private, so read the file with `gh api`.
```

> [!NOTE]
> The repository is a private preview, so run `gh auth login` first. You also need [uv](https://docs.astral.sh/uv/getting-started/installation/), and Docker or Podman unless you bring your own Oracle AI Database 26ai.

<details>
<summary>Install by hand</summary>

```bash
gh repo clone jasperan/oracle-vector-agent ~/.oracle-vector-agent/src
cd ~/.oracle-vector-agent/src
plugin/bin/oracle-vector-agent up        # local database container and models
scripts/install.sh                       # every supported agent on PATH, or name them
```

For a database you already have, replace `up`:

```bash
ORACLE_VECTOR_AGENT_PASSWORD='...' plugin/bin/oracle-vector-agent setup \
  --user me --host-dsn host:1521/service --load-models
```

</details>

## Works with

| Agent | Shapes | Know before you install |
| --- | --- | --- |
| **Claude Code** | Bash, Read, Grep | needs 2.1.287 or later |
| **Codex CLI** | shell, MCP tools | trust the hooks once in `/hooks`; exit codes are not in the hook event |
| **Gemini CLI** | shell, reads, search, MCP tools | shaped results arrive marked as blocked, with a note that they are not |
| **Qwen Code** | shell, reads, search, MCP tools | output of failing commands cannot be replaced |
| **Cline** | commands, reads, search | hooks get three seconds, so it ranks fewer lines |
| **pi** | bash, read, grep, find, ls | |
| **OpenCode** | shell, read, grep, glob | version 2 |
| **Crush**, any MCP client | tools of the MCP servers you proxy | built-in tools stay as they are |

Each one was tested end to end with its real binary. [Details and limits](docs/HARNESS-PLUGINS.md).

## How it works

```mermaid
flowchart LR
  tool[Tool finishes] --> adapter[Agent hook]
  adapter --> engine[Engine]
  engine -- original --> db[(Oracle AI Database)]
  engine -- candidate lines + task --> db
  db -- relevance scores --> engine
  engine -- short result --> model[Model]
  model -. reads omitted lines .-> db
```

1. **The tool runs as usual.** Commands are never changed.
2. **The engine recognizes the output:** test report, JSON or table, source file, document, search result, diff, log, or plain text. Each has its own rules. Test reports drop passing lines and keep every failure that fits; JSON becomes one row per line; source files become a map of declarations plus the function you asked about.
3. **A cross-encoder ranks lines against your request.** Source files, JSON, and tables are cut by rules alone. It is an ONNX model inside the database, called with SQL `PREDICTION`. It reads the request and each line together, so nothing is embedded, and it looks only at this result, never at earlier runs. No text goes to an outside service.
4. **The original is stored before anything is dropped.** The result ends with a `local://` reference, and the model can read any range of it.

### One tool call, start to finish

Captured from pi. The request was "Run `cat app.log`. Why was ada signed out?", and the file is [`app.log`](plugin/tests/fixtures/app.log) from the tests. `...` marks text cut for this page; `…` lines are real output.

```text
 1. THE TOOL RETURNS                                   160 lines, 6,797 chars
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 2026-12-21 INFO request 0 served in 0 ms                                 │
 │ 2026-12-21 INFO request 1 served in 1 ms                                 │
 │ ...                                                                      │
 │ 2026-12-21 ERROR token refresh failed: 401 unauthorized for user ada     │
 │ ...                                                                      │
 │ 2026-12-21 INFO request 159 served in 5 ms                               │
 └──────────────────────────────────────────────────────────────────────────┘
                                      │  the hook catches it before the model
                                      ▼
 2. THE HOOK SENDS THE ENGINE
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ {"op": "shape",                                                          │
 │  "intent": "Run `cat app.log`. Why was ada signed out?",                 │
 │  "input": {"tool": "bash", "command": "cat app.log",                     │
 │            "text": "2026-12-21 INFO request 0 served in 0 ms\n..."}, ... │
 └──────────────────────────────────────────────────────────────────────────┘
                                      │  recognized as a log; rules pick the
                                      ▼  60 most promising lines
 3. THE CROSS-ENCODER SCORES EACH LINE AGAINST THE REQUEST, IN ORACLE
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 0.0725  2026-12-21 ERROR token refresh failed: 401 unauthorized for ...  │
 │ 0.0324  2026-12-21 INFO request 28 served in 0 ms                        │
 │ 0.0324  2026-12-21 INFO request 13 served in 6 ms                        │
 │ ...     57 more                                                          │
 └──────────────────────────────────────────────────────────────────────────┘
                                      │  the original is stored in Oracle,
                                      ▼  then the other lines are cut
 4. THE MODEL SEES                                                  409 chars
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ … [lines 1-88 omitted]                                                   │
 │ 2026-12-21 INFO request 88 served in 4 ms                                │
 │ 2026-12-21 INFO request 89 served in 5 ms                                │
 │ 2026-12-21 ERROR token refresh failed: 401 unauthorized for user ada     │
 │ 2026-12-21 INFO request 91 served in 0 ms                                │
 │ 2026-12-21 INFO request 92 served in 1 ms                                │
 │ … [lines 94-158 omitted]                                                 │
 │ 2026-12-21 INFO request 158 served in 4 ms                               │
 │ 2026-12-21 INFO request 159 served in 5 ms                               │
 │                                                                          │
 │ Full output: local://000148.log:1-161                                    │
 └──────────────────────────────────────────────────────────────────────────┘
```

About 1,700 tokens became 103 (estimates). The error line stayed because a rule protects failures. Its score alone was too low, as the next section explains.

To see more, the model reads a range such as `local://000148.log:80-100`, and the hook answers from Oracle.

### Why a line is cut

Nothing marks a line as unhelpful. Every line starts out cut, and has to earn its place in one of three ways:

1. **A rule protects it.** In a log: the strongest failures, the last two lines, and the exit status.
2. **It scores at least 0.24 for your request.** A quarter of the score is simple text matching: words shared with the request, and words like `error` or `failed`. The other three quarters come from the cross-encoder, which judges whether the line answers the request. Only the 60 lines that match best on text get that second look; the rest keep their quarter.
3. **It sits next to a line that was kept,** so the model sees some context: two lines each way in logs and test reports, one in most other output.

Protected lines go in first, then the highest scores, until a size limit is reached. Whatever is left is cut.

So the same line can be kept for one question and cut for another. Here is the log from above with three ordinary lines added, and three different requests:

| Line | "Did the nightly backup finish?" | "Who switched on the new checkout?" | "When did ada change her email address?" |
| --- | --- | --- | --- |
| `nightly backup finished, 14 GB written to…` | **0.82, kept** | 0.05, cut | 0.05, cut |
| `feature flag new-checkout switched on by grace` | 0.05, cut | **0.84, kept** | 0.05, cut |
| `user ada changed her email address to…` | 0.08, cut | 0.08, cut | **0.85, kept** |
| `ERROR token refresh failed: 401 unauthorized…` | **0.13, kept by rule** | **0.13, kept by rule** | **0.31, kept** |
| `request 0 served in 0 ms` | 0.08, cut | 0.08, cut | 0.10, cut |

Other output has its own idea of what earns a place:

| Output | What stays |
| --- | --- |
| Test report | failures and the summary; passing tests are cut |
| Source file | declarations, and the body of any function the request names |
| JSON or table | up to 10 rows: those that report a failure or share words with the request, and the last one |
| Document | headings, and the best lines of the three most relevant sections |

The choice can be wrong. That is why every cut is marked with its line numbers, and the original stays one read away.

Some output is left alone: results under 800 characters or 20 lines, files under 6,000 characters and 160 lines (except logs), and line ranges the model asked for itself. If the database is down or slow, the model gets the original result.

For long LangGraph conversations, Oracle Vector Agent’s [pre-model hook](python/README.md#langgraph) uses the same ranker to shorten what the model sees. It keeps recent steps intact, can condense or omit older steps, and keeps each tool call with its result. The graph retains the full history.

Persistence is separate: `VectorAgentGraph` uses [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) to save checkpoints and compaction plans in Oracle.

## Measured results

### A real bug-fixing task

A small invoicing project with 463 tests and 9 failures across 5 modules. pi with `deepseek-v4.1-flash` had to find and fix the bugs without touching the tests. Five runs without extensions, five with only this one, alternating, same prompt.

| Median of 5 (range) | Without | With | Change |
| --- | ---: | ---: | ---: |
| All tests and a hidden check pass | 5 of 5 | 5 of 5 | same |
| First failing test report, chars | 44,093 | **5,636** | **−87%** |
| All tool output, chars | 91,979 (91,101–93,209) | **18,632** (16,097–21,796) | **−80%** |
| Uncached input tokens | 38,822 (30,149–84,120) | **16,529** (10,491–19,994) | **−57%** |
| Cached input tokens | 102,219 (51,456–140,288) | **76,288** (62,208–103,493) | **−25%** |
| Cost, USD | 0.0074 (0.0055–0.0137) | **0.0040** (0.0031–0.0047) | **−47%** |
| Output tokens | **1,535** (1,281–2,257) | 2,301 (1,883–2,491) | +50% |
| Tool calls | **11** (4–19) | 17 (6–21) | +55% |
| Wall time, seconds | **25** (19–356) | 40 (36–47) | +57% |

All 9 failing test names and assertions were in the shortened report, and none of the 454 passing lines.

> [!IMPORTANT]
> It is cheaper, not faster. The agent took more steps and more time with the extension. Part of that is ranking, on a machine that was heavily loaded with other work. This is one task with one model, so measure on your own before you rely on the numbers.

### Time per result

Measured from hook start to answer, database on the same busy machine (load average about 100 on 30 cores), median of nine:

| Result | Size | Shortened to | Time |
| --- | ---: | ---: | ---: |
| `pytest -q`, 81 tests | 2,545 chars | 455 chars (−82%) | 0.38 s |
| `cat app.log`, 160 lines | 6,797 chars | 409 chars (−94%) | 1.63 s |
| 20 short lines | under 800 chars | untouched | 0.11 s |

### Built-in benchmark

`oracle-vector-agent bench` checks that the evidence each case needs survives.

| Case | Tokens | Reduction | Evidence kept |
| --- | ---: | ---: | ---: |
| Test report | 1,191 → 168 | 86% | 100% |
| Service log | 1,556 → 108 | 93% | 100% |
| JSON response | 3,170 → 78 | 98% | 100% |
| Documentation | 1,891 → 420 | 78% | 100% |
| Source file | 1,514 → 419 | 72% | 100% |
| Conversation | 927 → 222 | 76% | 100% |

These are small fixtures written for this project. They catch regressions; they do not predict your savings.

## Commands

```bash
alias ova=~/.oracle-vector-agent/bin/oracle-vector-agent

ova doctor                    # is the database ready?
ova stats --all               # tokens saved so far
ova prune --days 30           # delete older stored output
ova expand 'local://000101.log:9-80'
pytest | ova shape --tool bash --command pytest --query "fix the failing test"
ova spot src/app.py --query "where are plans built?" --top 10
```

In pi, `/oracle-vector-agent` shows the savings of the current session.

> [!WARNING]
> Tool output can contain secrets, and the originals are stored until you delete them with `prune`. Use a database you trust.

## Stack

| Component | Role |
| --- | --- |
| [Oracle AI Database 26ai](https://www.oracle.com/database/free/) | Stores original tool output, statistics, and compaction plans; runs the ONNX models |
| [`oracledb`](https://oracle.github.io/python-oracledb/) | Python driver for schema setup, reranking, and persistence |
| [`oracleagentmemory` (OAMP)](https://docs.oracle.com/en/database/oracle/agent-memory/) | Optional memory of tasks and compactions across a session |
| [`langchain-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/oracledb) | Optional `OracleVS` recall for long lists |
| [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) | `OracleSaver` checkpoints and `OracleStore` plans for LangGraph apps |
| [`onnx2oracle`](https://github.com/jasperan/onnx2oracle) | Loads open-source ONNX embedding and reranker models into Oracle |

Default in-database models:

- `MS_MARCO_MINILM_L_12_V2`: [`cross-encoder/ms-marco-MiniLM-L-12-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L12-v2) reranker (134.3 MB ONNX, Apache-2.0).
- `ALL_MINILM_L6_V2`: [`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) embedding (90.7 MB ONNX, 384 dimensions, Apache-2.0).

Optional higher-quality reranker: `MS_MARCO_ELECTRA_BASE` ([`cross-encoder/ms-marco-electra-base`](https://huggingface.co/cross-encoder/ms-marco-electra-base), 438.8 MB, Apache-2.0). Load it with `onnx2oracle` and set `ORACLE_VECTOR_AGENT_RERANKER_MODEL=MS_MARCO_ELECTRA_BASE`; it is slower per line.

## Documentation

| | |
| --- | --- |
| [`prompt.md`](prompt.md) | Setup instructions for agents |
| [`docs/HARNESS-PLUGINS.md`](docs/HARNESS-PLUGINS.md) | Every agent: install, limits, configuration |
| [`docs/PLUGIN-ORACLE.md`](docs/PLUGIN-ORACLE.md) | Engine, schema, models, privileges |
| [`python/README.md`](python/README.md) | Python API |

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Nothing is shortened | Run `doctor`. Then set `ORACLE_VECTOR_AGENT_DEBUG=1` and start the agent; it prints why a result was left alone. |
| Codex ignores it | Open `/hooks` in Codex and trust the two hooks. |
| `doctor` reports missing models | Run `up` again; it loads what is missing. |
| The daemon does not start | Read the newest `.log` in `~/.oracle-vector-agent/run/`. |

## Development

```bash
cd python && uv sync --extra dev
ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN='user/password@host:port/service' .venv/bin/python -m pytest -q
cd .. && ORACLE_VECTOR_AGENT_DSN='user/password@host:port/service' npm test
```

The adapters need Node 22.18 or later. Without a DSN, tests that need Oracle are skipped.

## License

[MIT](LICENSE)
