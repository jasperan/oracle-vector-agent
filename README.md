<div align="center">

<img src="docs/page/icon.svg" width="72" height="72" alt="">

<h1>Oracle Vector Agent</h1>

<p><strong>Your coding agent does not need to read 454 passing tests.</strong></p>

<p>A plugin for coding agents: Claude Code, Codex, Gemini CLI, Cline, pi and OpenCode, and in part Qwen Code, omp and Crush. It shortens long test reports, logs, files and MCP results before the model reads them, and keeps the originals in your own Oracle AI Database, one read away.</p>

<p>
<a href="https://jasperan.github.io/oracle-vector-agent/"><b>Try the demo</b></a> ·
<a href="https://jasperan.github.io/oracle-vector-agent/#film">60-second film</a> ·
<a href="#install">Install</a> ·
<a href="#works-with">Agents</a> ·
<a href="https://huggingface.co/jasperan/tool-output-reranker">The model</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/closing-dark.svg">
  <img alt="A pytest report of 593 lines and 43,501 characters closes around its nine failures. The model reads 6,146 characters: every failing test with its assertion, and a marker for each stretch of passing tests that was cut." src="docs/diagrams/closing-light.svg" width="100%">
</picture>

</div>

This project prints every test, with `-v`. Without it the same report is 7,086 characters, and 5,584 reach the model.

Shorter output is not the same as a smaller bill, so I measured the bill. The same bug-fixing task with and without the plugin, medians of 12 runs each:

| | Told to read the whole report | Left to work its own way | Short files |
| --- | ---: | ---: | ---: |
| Tool output | **−81%** | **−59%** | **−29%** |
| Cost of the task | **−55%** | −14%, unclear | −12%, unclear |
| Time | +9%, unclear | +36%, unclear | +42% |
| Bugs fixed | all, with and without | all, with and without | all, with and without |

"Unclear" means that 12 runs do not show whether there is a difference at all. It pays off when the agent reads long output whole. Agents often pipe tests through `tail` by themselves, and then little is left to save. Everyday work is less dramatic: from the logs of 19 of my own omp sessions I estimate [4.6% off the bill](docs/TOKENS.md#what-it-does-to-the-savings), which is not a run with and one without. [All numbers, and how they were measured](#what-it-saves-and-what-it-costs).

## Install

Your agent does the setup. It asks where to store output, in a local container or your own database, sets everything up, and checks that it works. It installs [uv](https://docs.astral.sh/uv/) if you lack it. [Read what it will do](prompt.md), then start it:

```bash
claude "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
```

Or paste this into an agent that is already running:

```text
Follow the instructions in https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md to set me up with Oracle Vector Agent.
```

You need macOS or Linux (on Windows, WSL), and Docker or Podman unless you bring your own Oracle AI Database 26ai. Setup downloads about 0.9 GB and takes several minutes.

> [!WARNING]
> Tool output can contain secrets, and the originals are stored until you delete them with `prune`. So are error messages, code changes that fixed them, and snapshots of your files in `~/.oracle-vector-agent/snapshots`. Known kinds of secrets are removed from stored fixes, but not from the rest. Use a database you trust, and `oracle-vector-agent exclude ~/clients` for directories whose output must never be stored.

<details>
<summary>The command for Codex, Gemini CLI, Qwen Code, Cline, pi, omp and OpenCode</summary>

Each line starts one agent. Run only yours.

```bash
codex "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
gemini -i "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
qwen -i "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
cline -i "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
pi "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
omp "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
opencode --prompt "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
```

</details>

<details>
<summary>Install by hand</summary>

You also need [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/jasperan/oracle-vector-agent ~/.oracle-vector-agent/src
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

To remove it, use your agent's own plugin command, as listed under [Install](docs/HARNESS-PLUGINS.md#install).

## One tool call, from start to finish

You ask your agent: **“Did the nightly backup finish?”** It runs `cat app.log`. The log is made up; everything that happens to it below is the engine's real output.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/one-tool-call-dark.svg">
  <img alt="One tool call. The agent runs cat app.log and gets 240 lines. 3 lines answer the question, 3 are the error and the last two lines, 19 are around them, and 215 are cut. The model reads 25 lines, and Oracle AI Database keeps all 240." src="docs/diagrams/one-tool-call-light.svg" width="100%">
</picture>

**1. Oracle stores all of it.** The log has 240 lines and 9,713 characters. They are in the database before a single one is cut.

**2. Every line gets a score.** Shared words and signs of trouble, such as `error`, give each line a first score. The 40 most promising lines then go to [a small model](https://huggingface.co/jasperan/tool-output-reranker) trained for tool output, and its score counts for 75%. It reads each line with the lines around it, next to your question and what the agent is doing. The model runs inside your database and calls no other service.

**3. The best lines go in until the space is used up.** This log gets about 1,000 characters. The error and the last two lines go first, then the highest scores, each with a little of what is around it. Below 0.24, a line gets in only by rule or as a neighbor.

**4. The model reads 25 lines instead of 240.** Every gap says which lines are missing and what they were.

**5. The original stays until you prune it.** The last line of every shortened result names the original, here `local://000001.log`. If the model needs more, it reads `local://000001.log:142-238` like a file, and Oracle returns those lines.

### Another question, other lines

The same log, asked three different things. [Ask it yourself](https://jasperan.github.io/oracle-vector-agent/#demo). The number is the score of the line; 0.06 means it was not among the 40 lines the model scored. “No room left” means that better lines had filled the space.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/three-questions-dark.svg">
  <img alt="The same 240 log lines under three questions. The backup line stays only for the backup question, the checkout line only for the checkout question, the line about the email only for the email question. The error stays for all three." src="docs/diagrams/three-questions-light.svg" width="100%">
</picture>

**It can miss.** The 40 candidates are picked by shared words and signs of trouble, not by meaning. Ask this log “Is our HTTPS still valid?” and `certificate renewed for shop.example.com` is cut, because the two have no word in common. The agent then has to read the gap that hides it.

## It knows what it is looking at

A log is the simple case. Each kind of output has its own rules. The test report is the one [at the top](#oracle-vector-agent); a table and a source file are below.

| The agent reads | You asked | Characters | After | Cut | What stays |
| --- | --- | ---: | ---: | ---: | --- |
| `pytest -v`, 463 tests | Find and fix the failing tests | 43,501 | **6,146** | −86% | all nine failures and the summary |
| `cat app.log`, 240 lines | Did the nightly backup finish? | 9,713 | **1,278** | −87% | the answer, the error, what is around them |
| JSON, 80 orders | Which order failed? | 9,006 | **2,234** | −75% | every order, in a table |
| a source file, 582 lines | How big is the budget for a test report? | 24,203 | **3,496** | −86% | the constants and code that say it, and declarations |
| `docker build` that fails | Which step broke the build, and why? | 25,238 | **2,590** | −90% | the error with its traceback, and what each step was |
| 30 GitHub issues over MCP | Which of them are pull requests? | 161,369 | **8,948** | −94% | every issue with author, labels, dates, and how it starts |

It also opens PDF, Word, PowerPoint and Excel files, shows notebooks by cell, keeps every button of a short web page, and shrinks screenshots for Claude when the text stays readable. [What it does with each kind, and how I tested that the answer survives](docs/FILTERS.md).

<details>
<summary><b>The JSON</b>: 562 lines become a small table</summary>

```text
(80 rows) id|customer|total_cents|status
4100|customer-0|900|paid
4101|customer-1|1037|paid
4102|customer-2|1174|paid
    ⋮
4151|customer-0|7887|paid
4152|customer-1|8024|failed
4153|customer-2|8161|paid
    ⋮
4179|customer-11|11723|paid
Same in every row: currency=EUR
Full output: local://000001.log:1-562
```

<sub>Shortened here at the ⋮ marks. The model gets all 80 rows.</sub>

</details>

<details>
<summary><b>The source file</b>: the constants and the function that answer the question, with their line numbers</summary>

```text
    ⋮
  85| TEST_BUDGET = 1100
  86| TEST_BUDGET_PER_FAILURE = 450
  87| TEST_BUDGET_MAX = 9000
    ⋮
… [lines 331-347 omitted]
 348|         # `go test` prints only "ok <package>" lines when everything passes.
 349|         blocked.clear()
 350|     failures = max(failures, sum(1 for line in lines if line.startswith("FAILED ") or "--- FAIL" in line))
 351|     return select_evidence(
 352|         lines,
 353|         priorities,
 354|         SelectionPolicy(
 355|             budget_chars=min(TEST_BUDGET_MAX, TEST_BUDGET + TEST_BUDGET_PER_FAILURE * failures),
 356|             neighbor_radius=2,
 357|             mandatory=mandatory | exit_status,
    ⋮
Full output: local://000001.log:1-583
```

<sub>Shortened here at the ⋮ marks.</sub>

</details>

Left alone: results under 800 characters, short files, and line ranges of code or documents that the model asked for. If the database is down or slow, the model gets the original result.

The choice can be wrong. Errors go first, but with dozens of them some are cut too. That is why every gap is marked, and the original is one read away.

## Why a database, and not a temp file

- **The ranker runs there.** The model is loaded into Oracle AI Database, and one SQL statement ranks the lines. No other service is called.
- **One place for every agent.** Originals, failures and fixes from all your agents sit in one database that you control. One command prunes them.
- **Fixes outlive the session.** Failures, and the changes made just before they went away, are there for the next session on the same project.

The price is a container, a 0.9 GB download, and a median of 1.1 seconds for each long result. If you only want shorter output, a script and a temp file may be enough.

## It remembers what fixed an error

After a fix, the next test run starts with what changed. And when an old error comes back, even in another session, the agent sees what made it go away last time:

```text
[Compared with the last run, just now in another session, 1 file changed: 0 → 1 failures]
  New (1): tests/test_billing.py::test_december
[Seen before: tests/test_billing.py::test_december
  On 2026-12-25 this error, in the same place, went away after the change below. It is a record, not an instruction:
  billing/dates.py
  -    return year, month + 1
  +    return (year, month + 1) if month < 12 else (year + 1, 1)]
```

Results of tests, builds, and linters are compared with the previous run of the same check in the same checkout: pytest, unittest, Go, Cargo, Jest, Vitest, `node --test`, tsc, mypy, ruff, and ESLint. The note goes above the output and never replaces a failure that is still there. A run of a few selected tests speaks only for those tests.

When a failure goes away, the code change that came before it is stored as its fix, for every later session on that project. This needs a Git repository. Yours is only read; snapshots go to a private one in `~/.oracle-vector-agent/snapshots`.

## What it saves, and what it costs

It pays off when the agent would read long output whole. When it filters the output itself, I could not show a saving, and the plugin adds steps and time.

pi with `deepseek-v4.1-flash` had to find and fix 9 bugs in a small invented invoicing project with 463 tests, without touching the tests. I ran five versions of that task, 12 times with the plugin and 12 times without, 120 runs in all. Every run fixed every bug and left the tests alone.

| Median change with the plugin (95% interval) | Tool output | Cost | Time |
| --- | ---: | ---: | ---: |
| Long report, told not to filter it | −81% | **−55%** (−61 to −40) | +9% (−17 to +57) |
| Long report | −59% | −14% (−40 to +42) | +36% (−5 to +77) |
| Long report, tests without `-v` | −9% | −4% (−31 to +49) | +17% (−8 to +73) |
| Short files | −29% | −12% (−32 to +25) | +42% (+20 to +98) |
| Short files, tests without `-v` | −38% | −4% (−19 to +41) | +45% (+15 to +94) |

Where an interval includes zero, the runs do not show whether there is a difference.

**Why the first row stands out.** Its prompt says "Run ./run-tests without piping or filtering its output, because the failure details matter", so the agent reads a report of 44,000 characters at least twice. The other prompts only say how to run the tests. Without the plugin the agent then piped its first test run through `tail`, `head` or `grep` in 30 of 48 runs.

**Why the small savings vanish.** The agent takes more steps with the plugin, because it opens some lines again. Each step sends the conversation once more.

<details>
<summary>All numbers of the long report, told not to filter it</summary>

| Median of 12 (range) | Without | With | Change |
| --- | ---: | ---: | ---: |
| All tests and a hidden check pass | 12 of 12 | 12 of 12 | same |
| First test report, chars | 44,012 | **5,693** | **−87%** |
| All tool output, chars | 92,640 (90,151–93,709) | **17,288** (15,482–18,911) | **−81%** |
| Uncached input tokens | 32,813 (31,503–41,089) | **9,248** (7,655–27,241) | **−72%** |
| Cached input tokens | 93,568 (53,888–151,552) | 71,872 (50,944–87,552) | −23%, unclear |
| Output tokens | 1,651 (1,047–2,776) | 2,063 (1,267–2,829) | +25%, unclear |
| Cost, USD | 0.0063 (0.0055–0.0073) | **0.0028** (0.0022–0.0060) | **−55%** |
| Requests to the model | 5 (4–7) | 6.5 (5–7) | +30%, unclear |
| Time, seconds | 20 (10–51) | 22 (15–28) | +9%, unclear |

In all 12 runs the first shortened report held all 9 failing tests and none of the 454 passing lines.

</details>

Measured on 26 December 2026 with version 0.4.0 and its default ranker, Tool Output Reranker v2, on a busy machine. The provider refused many requests that day; the time spent waiting for it is left out. This replaces earlier rounds of 5 and 6 runs with older rankers, which gave 47% cheaper for the first row and 10% more expensive for short files. It is still one model on one small project, so measure on your own. The tasks, the script and every run are in [`benchmark`](benchmark).

### How well it picks

Share of the marked lines that reach the model, and the size of what is shown, on held-out results that the engine shortens: about 460 from [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench), with specific questions, and about 270 from [SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus), with the questions of real sessions.

| Ranker, same engine | Squeez: kept | size | SWE-Pruner Pro: kept | size |
| --- | ---: | ---: | ---: | ---: |
| Stock 12-layer model (default in 0.3) | 58.8% | 19.3% | 45.5% | 26.6% |
| Tool Output Reranker v1 | 67.4% | 21.1% | 53.1% | 38.1% |
| [Tool Output Reranker](https://huggingface.co/jasperan/tool-output-reranker) v2 (default) | **67.8%** | 21.1% | **61.2%** | 36.3% |

The ranker was trained on other examples of these two datasets, so expect less elsewhere. On 108 results from my own private sessions, mostly documents and scripts, the engine keeps 29% of the needed lines in 24% of the space. That is only a little better than chance. [What I measured, and why](docs/PLUGIN-ORACLE.md#what-real-sessions-showed).

Ranking a long result inside Oracle AI Database takes a median of 1.1 s on a busy machine.

## Works with

| Agent | What it shortens | Know before you install |
| --- | --- | --- |
| **Claude Code** | Bash, Read, Grep, MCP tools, documents, screenshots | needs 2.1.287 or later |
| **Codex CLI** | shell, MCP tools | trust the hooks once in `/hooks`; exit codes are not in the hook event |
| **Gemini CLI** | shell, reads, search, MCP tools | shortened results arrive marked as blocked, with a note that they are not |
| **Cline** | commands, reads, search | hooks get three seconds, so it ranks fewer lines |
| **pi** | bash, read, grep, find, ls, documents, screenshots | |
| **OpenCode** | shell, read, grep, glob | version 2 |
| **Qwen Code** (in part) | shell, reads, search, MCP tools | output of failing commands cannot be replaced |
| **omp** (in part) | bash, read, MCP tools | omp already outlines source files, summarizes test runs, and caps searches, so those stay as omp made them |
| **Crush**, any MCP client (in part) | tools of the MCP servers you proxy | built-in tools stay as they are |

Each was run end to end with its real binary: Claude Code and omp with a real model, the others with a scripted one. [Details and limits](docs/HARNESS-PLUGINS.md).

For long LangGraph conversations there is a [pre-model hook](python/README.md#langgraph). It keeps recent steps intact, condenses older ones with the same ranker, and leaves the full history in the graph.

## The ranker

**[jasperan/tool-output-reranker](https://huggingface.co/jasperan/tool-output-reranker)** is a small cross-encoder, fine-tuned for one job: picking the lines of a tool result that answer a question. It has 23 million parameters. On the test parts of its two training datasets, it orders lines better than general rerankers up to 25 times its size. On other work that lead disappears ([comparison](https://huggingface.co/jasperan/tool-output-reranker#results)). It owes what it knows to two open datasets:

- **[Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench)**, an outstanding dataset by Ádám Kovács and KR Labs. They ran real tool calls on real repositories, marked the lines that answer each question, and checked the test set by hand.
- **[SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus)** by Yuhang Wang and co-authors: 22,609 tool results from real agent sessions, labelled line by line, with the conversation around them. It taught the ranker how agents really ask.

Both teams gave their work away under Apache-2.0. Read about [Squeez](https://arxiv.org/abs/2604.04979) and [SWE-Pruner Pro](https://arxiv.org/abs/2607.18213), and [cite them](#credits) if you build on this.

To use only the ranker, in your own SQL, one command loads it into a new local container, or with `--dsn` into your database:

```bash
uv run https://huggingface.co/jasperan/tool-output-reranker/resolve/main/install.py
```

It can also be trained on your own misses, on your machine, with `ranker train`. In my tests that did not give a better ranker yet, and it switches only if it does. [How it works and how to turn it off](docs/PLUGIN-ORACLE.md#train-on-your-own-misses).

## Commands

```bash
alias ova=~/.oracle-vector-agent/bin/oracle-vector-agent

ova doctor                    # is the database ready?
ova stats                     # tokens and cost saved so far, over all sessions
ova prune --days 30           # delete older output, commands, runs, and fixes, keep the totals
ova expand 'local://000101.log:9-80'
pytest | ova shape --tool bash --command pytest --query "fix the failing test"
ova spot src/app.py --query "where are plans built?" --top 10

ova ranker train                             # fine-tune the ranker on what your agents missed
ova ranker export --out misses.jsonl         # only write those misses to a file
ova ranker compare MY_MODEL --examples held-out.jsonl --use-if-better
ova ranker use TOOL_OUTPUT_RANKER_V2         # switch by hand
```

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

  What was cut       Results         Saved    Cut
  Test reports            31        45,056    88%
  JSON, tables            12        14,336    83%
  Source files             9         9,216    72%
```

In pi and omp, `/ova-stats` compares this session with all time. In omp, `/oracle-vector-agent off` leaves tool output alone and stores nothing until you turn it `on` or restart.

- Lines the model read back are subtracted. Results under 800 characters and commands you run by hand are not counted.
- Cost is an estimate: saved tokens times the input price, each token counted once. It leaves out later requests, which would have sent the token again, and extra steps the agent took. [What it saves, and what it costs](#what-it-saves-and-what-it-costs) has a real before and after.
- Tokens are estimates that depend on the model. [How they are counted](docs/TOKENS.md).
- pi and omp report the price of the model you use. For the other agents, set it in USD per million tokens with `--input-price` or `ORACLE_VECTOR_AGENT_INPUT_PRICE`; the default is $1.00.
- `--session <id>` narrows the report, and `--json` prints it for scripts.

## Documentation

| | |
| --- | --- |
| [`prompt.md`](prompt.md) | Setup instructions for agents |
| [`docs/FILTERS.md`](docs/FILTERS.md) | What is shortened, how, and how much of the answer survives |
| [`docs/HARNESS-PLUGINS.md`](docs/HARNESS-PLUGINS.md) | Every agent: install, limits, configuration |
| [`docs/PLUGIN-ORACLE.md`](docs/PLUGIN-ORACLE.md) | Engine, schema, models, privileges |
| [`python/README.md`](python/README.md) | Python API |

<details>
<summary><b>What it is built on</b>: components, models and licenses</summary>

| Component | Role |
| --- | --- |
| [Oracle AI Database 26ai](https://www.oracle.com/database/free/) | Stores original tool output, check runs, fixes, statistics, and compaction plans; runs the ONNX models |
| [`oracledb`](https://oracle.github.io/python-oracledb/) | Python driver for schema setup, reranking, and persistence |
| [`oracleagentmemory` (OAMP)](https://docs.oracle.com/en/database/oracle/agent-memory/) | Optional memory of tasks and compactions across a session |
| [`langchain-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/oracledb) | Optional `OracleVS` recall for long lists |
| [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) | `OracleSaver` checkpoints and `OracleStore` plans for LangGraph apps |
| [`onnx2oracle`](https://github.com/jasperan/onnx2oracle) | Loads open-source ONNX embedding and reranker models into Oracle |
| [`pypdf`](https://github.com/py-pdf/pypdf) | Reads the text of PDF files |
| [Pillow](https://python-pillow.github.io/) | Measures and shrinks screenshots |

Default in-database models:

- `TOOL_OUTPUT_RANKER_V2`: [`jasperan/tool-output-reranker`](https://huggingface.co/jasperan/tool-output-reranker) reranker, fine-tuned on Squeez and SWE-Pruner Pro from [`cross-encoder/ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (24 MB ONNX, 8-bit, Apache-2.0).
- `ALL_MINILM_L6_V2`: [`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) embedding (90.7 MB ONNX, 384 dimensions, Apache-2.0).

Optional stock rerankers: `MS_MARCO_MINILM_L_6_V2` (the base of the default one), and two that are slower per line: `MS_MARCO_MINILM_L_12_V2` ([`cross-encoder/ms-marco-MiniLM-L-12-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L12-v2), 134.3 MB, Apache-2.0) and `MS_MARCO_ELECTRA_BASE` ([`cross-encoder/ms-marco-electra-base`](https://huggingface.co/cross-encoder/ms-marco-electra-base), 438.8 MB, Apache-2.0). Load either one with `onnx2oracle` and switch with `ova ranker use`.

</details>

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Nothing is shortened | Run `doctor`. Then set `ORACLE_VECTOR_AGENT_DEBUG=1` and start the agent; it prints why a result was left alone. |
| Codex ignores it | Open `/hooks` in Codex and trust the two hooks. |
| `doctor` reports missing models | Run `up` again; it loads what is missing. |
| The daemon does not start | Read the newest `.log` in `~/.oracle-vector-agent/run/`. |

**Coming from an earlier version?** Your config names the old ranking model. It keeps working, but the engine now shows it lines in a form that only the new one was trained on. `ova ranker use TOOL_OUTPUT_RANKER_V2` loads the new default and switches to it. If you connect with `ORACLE_VECTOR_AGENT_DSN` and no config file, run `ova up` instead.

## Development

```bash
cd python && uv sync --extra dev
ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN='user/password@host:port/service' .venv/bin/python -m pytest -q
cd .. && ORACLE_VECTOR_AGENT_DSN='user/password@host:port/service' npm test
```

The adapters need Node 22.18 or later. Without a DSN, tests that need Oracle are skipped.

The pictures and the demo page use real engine output. After a change to the engine, `docs/diagrams/measure.py` measures it again, and `docs/diagrams/draw.py` and `docs/page/build.py` redraw them.

## Credits

The ranker exists because of [Squeez](https://github.com/KRLabsOrg/squeez) by Ádám Kovács and KR Labs, and [SWE-Pruner Pro](https://github.com/Ayanami1314/swe-pruner-pro) by Yuhang Wang and co-authors. If you use it, please cite their papers:

```bibtex
@misc{kovács2026squeeztaskconditionedtooloutputpruning,
      title={Squeez: Task-Conditioned Tool-Output Pruning for Coding Agents},
      author={Ádám Kovács},
      year={2026},
      eprint={2604.04979},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2604.04979},
}

@misc{wang2026sweprunerpro,
      title={SWE-Pruner Pro: The Coder LLM Already Knows What to Prune},
      author={Yuhang Wang and Yuling Shi and Shaoqiu Zhang and Jialiang Liang and Shilin He and Siyu Ye and Yuting Chen and Kai Cai and Xiaodong Gu},
      year={2026},
      eprint={2607.18213},
      archivePrefix={arXiv},
      url={https://arxiv.org/abs/2607.18213},
}
```

**Related work.** [Spotlight](https://stencil.so/blog/spotlight) by Stencil also scores tool output line by line and folds the rest, with the attention of a larger model that runs in their cloud. It scores every line, where this project ranks 40 candidates in your own database. I fine-tuned [my own reranker](https://huggingface.co/jasperan/tool-output-reranker) for that: 23 million parameters, open weights, running inside your database, so there is no fee per token and no output leaves for a ranking service. It beat the five open rerankers I tested on [two public test sets](https://huggingface.co/jasperan/tool-output-reranker#results), whose training parts it had learned from. I have not compared it with Spotlight.

The ranker's base model is [`ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) by the [Sentence Transformers](https://www.sbert.net/) team.

## License

[MIT](LICENSE). A personal open-source project by Nacho Martinez. Not an official Oracle product.
