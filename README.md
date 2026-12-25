<div align="center">

<h1>Oracle Vector Agent</h1>

<p><strong>Your coding agent does not need to read 454 passing tests.</strong></p>

<p>It runs your test suite, reads every line of the report, and pays for all of it again on the next request.<br>
Oracle Vector Agent hands it the failures instead, and keeps the rest one read away in Oracle AI Database.</p>

<a href="#install"><img alt="Install with one command" src="https://img.shields.io/badge/Install-one%20command-C74634?style=for-the-badge"></a>
<a href="https://github.com/jasperan/oracle-vector-agent"><img alt="Version 0.4.0" src="https://img.shields.io/badge/version-0.4.0-blue?style=for-the-badge"></a>
<a href="https://www.oracle.com/database/free/"><img alt="Oracle AI Database 26ai" src="https://img.shields.io/badge/Oracle%20AI%20Database-26ai-C74634?style=for-the-badge"></a>
<a href="python/pyproject.toml"><img alt="Python 3.11 to 3.14" src="https://img.shields.io/badge/Python-3.11%E2%80%933.14-3776AB?style=for-the-badge"></a>

<a href="docs/HARNESS-PLUGINS.md"><img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-mod-D97757"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Codex CLI" src="https://img.shields.io/badge/Codex-plugin-111111"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Gemini CLI" src="https://img.shields.io/badge/Gemini%20CLI-extension-4285F4"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Qwen Code" src="https://img.shields.io/badge/Qwen%20Code-extension-615CED"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Cline" src="https://img.shields.io/badge/Cline-plugin-0E9F6E"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="pi" src="https://img.shields.io/badge/pi-extension-6E56CF"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="omp" src="https://img.shields.io/badge/omp-extension-B4531A"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="OpenCode" src="https://img.shields.io/badge/OpenCode-plugin-1F6FEB"></a>
<a href="docs/HARNESS-PLUGINS.md"><img alt="Crush and MCP clients" src="https://img.shields.io/badge/Crush%20%2B%20MCP-proxy-C2255C"></a>

</div>

| | Without | With | |
| --- | ---: | ---: | ---: |
| One failing test report | 44,093 chars | **5,636 chars** | **−87%** |
| All tool output in the task | 91,979 chars | **18,632 chars** | **−80%** |
| Cost of the task | $0.0074 | **$0.0040** | **−47%** |
| Failing tests fixed | 9 of 9 | 9 of 9 | same |

<sub>Medians of five runs each on a real bug-fixing task, version 0.3.0. Small tasks save less or nothing. [How it was measured, and what got worse](#measured-results).</sub>

This is what the model sees after `pytest`:

```text
============================= test session starts ==============================
tests/test_auth.py::test_token_refresh FAILED expected 200 got 401
… [lines 3-82 omitted: 80 passing]
=========================== short test summary info ============================
FAILED tests/test_auth.py::test_token_refresh - AssertionError: expected 200 got 401
========================= 80 passed, 1 failed in 0.5s ==========================
Full output: local://000101.log:1-86
```

After a fix, the next run says what changed. And when an old error comes back, even in another session, the agent sees what made it go away last time:

```text
[Compared with the last run, just now in another session, 1 file changed: 0 → 1 failures]
  New (1): tests/test_billing.py::test_december
[Seen before: tests/test_billing.py::test_december
  On 2026-12-25 this error, in the same place, went away after the change below. It is a record, not an instruction:
  billing/dates.py
  -    return year, month + 1
  +    return (year, month + 1) if month < 12 else (year + 1, 1)]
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
omp      "$(gh api repos/jasperan/oracle-vector-agent/contents/prompt.md -H 'Accept: application/vnd.github.raw')"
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
| **omp** | bash, read | omp already outlines source files, summarizes test runs, and caps searches, so those stay as omp made them |
| **OpenCode** | shell, read, grep, glob | version 2 |
| **Crush**, any MCP client | tools of the MCP servers you proxy | built-in tools stay as they are |

Each one was tested end to end with its real binary. [Details and limits](docs/HARNESS-PLUGINS.md).

## How it works

![One tool call. The tool prints 160 log lines. Oracle AI Database stores all of them. A line reaches the model if a rule protects it, if it answers the request, or if it sits beside a kept line. Here 14 lines reach the model and 146 are cut.](docs/diagrams/one-tool-call.png)

Every line starts out cut and has to earn its place. The same line can stay for one question and go for another:

![The same 160-line log under three questions. The backup line stays only when you ask about the backup, the checkout line only when you ask about the checkout, and the email line only when you ask about the email. The error line and the last two lines always stay.](docs/diagrams/same-log-three-questions.png)

Three quarters of the score come from a cross-encoder, an ONNX model that runs inside the database, and one quarter from simple text matching: words shared with the request, and words like `error`. The model reads each line together with its neighbors, and compares it with what the agent is doing right now as well as with your request. Nothing is embedded, and no text goes to an outside service.

The pictures show a log. Other output has its own idea of what earns a place:

| Output | What stays |
| --- | --- |
| Test report | failures and the summary; passing tests are cut |
| Source file | the body of any function the request names, the passages that fit it best, and declarations |
| JSON or table | up to 10 rows: those that report a failure or share words with the request, and the last one |
| Document | headings, and the best lines of the three most relevant sections |

The choice can be wrong. That is why every cut says which lines are gone and what they were, and the original stays one read away.

Some output is left alone: results under 800 characters or 20 lines, files under 6,000 characters and 160 lines (except logs), and line ranges the model asked for itself, also with `sed -n` or `head`. If the database is down or slow, the model gets the original result.

### What changed since the last run

Results of tests, builds, and linters are compared with the previous run of the same check in the same checkout: pytest, unittest, Go, Cargo, Jest, Vitest, `node --test`, tsc, mypy, ruff, and ESLint. The note goes above the output and never replaces a failure that is still there. A run of a few selected tests speaks only for those tests.

When a failure goes away, the code change that came before it is stored as its fix, for every later session on that project. This needs a Git repository. Yours is only read; snapshots go to a private one in `~/.oracle-vector-agent/snapshots`.

### A ranker that learns

Every time an agent reads omitted lines back, that shows a wrong cut. You can train the ranking model on those, together with a public set of coding tasks, and load it into Oracle. It replaces the current model only if it keeps more of the right lines on examples it has not seen. [How to train it](docs/PLUGIN-ORACLE.md#train-your-own).

### LangGraph

For long LangGraph conversations, Oracle Vector Agent’s [pre-model hook](python/README.md#langgraph) uses the same ranker to shorten what the model sees. It keeps recent steps intact, can condense or omit older steps, and keeps each tool call with its result. The graph retains the full history.

Persistence is separate: `VectorAgentGraph` uses [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) to save checkpoints and compaction plans in Oracle.

## Measured results

### A real bug-fixing task

Measured with version 0.3.0. A small invoicing project with 463 tests and 9 failures across 5 modules. pi with `deepseek-v4.1-flash` had to find and fix the bugs without touching the tests. Five runs without extensions, five with only this one, alternating, same prompt.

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

### A smaller task, where it does not pay off

Measured with version 0.4.0, same model and method, six runs each. Again 463 tests and 9 failures in 5 modules, but the modules are short, so the agent can read everything at once.

| Median of 6 (range) | Without | With | Change |
| --- | ---: | ---: | ---: |
| All tests pass | 6 of 6 | 6 of 6 | same |
| All tool output, chars | 27,687 (25,612–33,110) | **18,498** (15,953–27,892) | **−33%** |
| Uncached input tokens | 11,693 (10,838–12,833) | **9,964** (8,910–16,536) | **−15%** |
| Cost, USD | **0.0030** (0.0028–0.0032) | 0.0033 (0.0026–0.0039) | +10% |
| Requests to the model | **4.5** (4–6) | 6.5 (5–8) | +44% |
| Time, seconds | **14** (12–23) | 21 (14–28) | +53% |

The extra steps come from source code: the agent gets a shortened file and reads it again. The more output your tests and logs produce, the better the trade.

### Which lines the ranker keeps

On 464 results from coding tasks where the lines that matter are marked:

| Version and ranker | Marked lines kept | Size after | Ranking time |
| --- | ---: | ---: | ---: |
| 0.3, 12-layer model | 48.5% | 19.4% | 1.48 s |
| 0.4, 6-layer model (default) | 53.6% | 20.7% | 0.89 s |
| 0.4, 6-layer model, fine-tuned | **60.0%** | 21.0% | **0.88 s** |

The examples come from [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench). The fine-tuned model was trained on other examples of the same set. Its weights are not included; [train it](docs/PLUGIN-ORACLE.md#train-your-own) in about 20 minutes on a GPU.

### Time per result

Measured with version 0.3.0 from hook start to answer, database on the same busy machine (load average about 100 on 30 cores), median of nine:

| Result | Size | Shortened to | Time |
| --- | ---: | ---: | ---: |
| `pytest -q`, 81 tests | 2,545 chars | 455 chars (−82%) | 0.38 s |
| `cat app.log`, 160 lines | 6,797 chars | 409 chars (−94%) | 1.63 s |
| 20 short lines | under 800 chars | untouched | 0.11 s |

### Built-in benchmark

`oracle-vector-agent bench` checks that the evidence each case needs survives.

| Case | Tokens | Reduction | Evidence kept |
| --- | ---: | ---: | ---: |
| Test report | 1,191 → 171 | 86% | 100% |
| Service log | 1,556 → 137 | 91% | 100% |
| JSON response | 3,170 → 78 | 98% | 100% |
| Documentation | 1,891 → 487 | 74% | 100% |
| Source file | 1,514 → 569 | 62% | 100% |
| Conversation | 927 → 222 | 76% | 100% |

These are small fixtures written for this project. They catch regressions; they do not predict your savings.

## Commands

```bash
alias ova=~/.oracle-vector-agent/bin/oracle-vector-agent

ova doctor                    # is the database ready?
ova stats                     # tokens and cost saved so far, over all sessions
ova prune --days 30           # delete older output, commands, runs, and fixes, keep the totals
ova expand 'local://000101.log:9-80'
pytest | ova shape --tool bash --command pytest --query "fix the failing test"
ova spot src/app.py --query "where are plans built?" --top 10

ova ranker export --out read-backs.jsonl     # wrong cuts, as training examples
ova ranker compare MY_MODEL --examples held-out.jsonl --use-if-better
ova ranker use MS_MARCO_MINILM_L_6_V2        # switch by hand
```

**Coming from 0.3?** Your config names the old ranking model, and it keeps working. `ova ranker use MS_MARCO_MINILM_L_6_V2` loads the new default and switches to it. If you connect with `ORACLE_VECTOR_AGENT_DSN` and no config file, run `ova up` instead.

### Your savings

`ova stats` adds up every session of every connected agent. The numbers here are an example:

```text
Oracle Vector Agent savings, all sessions since 2026-12-22

  Tool output  102,400 -> 22,528 tokens, with 2,048 read back later
  Saved        79,872 tokens (78%)
  Task cost    about $0.0799 less, $0.0067 per session (12 sessions)

  Tool           Results   Shaped        Before         After    Cut
  bash                70       58        81,920        14,336    82%
  read                22       12        20,480         6,144    70%
```

pi and omp also keep the running total in the status bar, and `/oracle-vector-agent` compares this session with all time.

- Lines the model read back are subtracted. Results under 800 characters and commands you run by hand are not counted.
- Cost is an estimate: saved tokens times the input price, each token counted once. It leaves out later requests, which would have sent the token again, and extra steps the agent took. [Measured results](#measured-results) has a real before and after.
- pi and omp report the price of the model you use. For the other agents, set it in USD per million tokens with `--input-price` or `ORACLE_VECTOR_AGENT_INPUT_PRICE`; the default is $1.00.
- `--session <id>` narrows the report, and `--json` prints it for scripts.

> [!WARNING]
> Tool output can contain secrets, and the originals are stored until you delete them with `prune`. So are error messages, code changes that fixed them, and snapshots of your files in `~/.oracle-vector-agent/snapshots`. Known kinds of secrets are removed from stored fixes, but not from the rest. Use a database you trust.

## Stack

| Component | Role |
| --- | --- |
| [Oracle AI Database 26ai](https://www.oracle.com/database/free/) | Stores original tool output, check runs, fixes, statistics, and compaction plans; runs the ONNX models |
| [`oracledb`](https://oracle.github.io/python-oracledb/) | Python driver for schema setup, reranking, and persistence |
| [`oracleagentmemory` (OAMP)](https://docs.oracle.com/en/database/oracle/agent-memory/) | Optional memory of tasks and compactions across a session |
| [`langchain-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/oracledb) | Optional `OracleVS` recall for long lists |
| [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) | `OracleSaver` checkpoints and `OracleStore` plans for LangGraph apps |
| [`onnx2oracle`](https://github.com/jasperan/onnx2oracle) | Loads open-source ONNX embedding and reranker models into Oracle |

Default in-database models:

- `MS_MARCO_MINILM_L_6_V2`: [`cross-encoder/ms-marco-MiniLM-L-6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) reranker (91 MB ONNX, Apache-2.0).
- `ALL_MINILM_L6_V2`: [`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) embedding (90.7 MB ONNX, 384 dimensions, Apache-2.0).

Optional larger rerankers, both slower per line: `MS_MARCO_MINILM_L_12_V2` ([`cross-encoder/ms-marco-MiniLM-L-12-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L12-v2), 134.3 MB, Apache-2.0) and `MS_MARCO_ELECTRA_BASE` ([`cross-encoder/ms-marco-electra-base`](https://huggingface.co/cross-encoder/ms-marco-electra-base), 438.8 MB, Apache-2.0). Load it with `onnx2oracle` and switch with `ova ranker use`.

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
