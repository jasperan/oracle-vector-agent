<div align="center">

<img src="docs/page/icon.svg" width="72" height="72" alt="">

<h1>Oracle Vector Agent</h1>

<p><strong>Your coding agent does not need to read 454 passing tests.</strong></p>

<p>A plugin for Claude Code, Codex, Gemini CLI and other coding agents. When a command prints too much, the model gets the lines that matter, and your own Oracle AI Database keeps the rest.</p>

<p>
<a href="https://jasperan.github.io/oracle-vector-agent/"><b>Try the demo</b></a> ·
<a href="https://jasperan.github.io/oracle-vector-agent/#film">60-second film</a> ·
<a href="#install">Install</a> ·
<a href="#more-examples">Examples</a> ·
<a href="#works-with">Agents</a> ·
<a href="https://huggingface.co/jasperan/tool-output-reranker">The model</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/closing-dark.svg">
  <img alt="A pytest report of 593 lines and 43,501 characters closes around its nine failures. The model reads 6,146 characters: every failing test with its assertion, and a marker for each stretch of passing tests that was cut." src="docs/diagrams/closing-light.svg" width="100%">
</picture>

</div>

<sub>The report comes from an invented invoicing project that prints every test, with `-v`. Without it the same report is 7,086 characters, and 5,584 reach the model.</sub>

## What it does

A coding agent works by running commands and reading what they print: test reports, build logs, GitHub issues, web pages. All of that text goes to the model, and you pay for it. Most of it says nothing new: this test passed, that package was unpacked.

This plugin sits between the command and the model. It works by itself, and you use your agent as before.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/how-dark.svg">
  <img alt="Your agent runs docker build, which prints 25,238 characters. The plugin stores all of them in Oracle AI Database, picks the lines that matter, and gives the model 2,586 characters. The model can read any cut line back." src="docs/diagrams/how-light.svg" width="100%">
</picture>

1. **It stores the original.** Every line goes into your Oracle AI Database before a single one is cut.
2. **It keeps what matters.** Errors, the lines that answer what you asked, and a little of what is around them. Where lines are missing, a note says which ones and what they were: `… [lines 63-112 omitted: 40 downloads, …]`.
3. **The model can look again.** The last line of a shortened result names the original. The model reads the missing lines from there, like from a file.

Short results are left alone. If the database is down, the model gets the original.

## Install

One line, and your agent does the rest. It installs [uv](https://docs.astral.sh/uv/) if you lack it, then sets up and checks:

- **the database:** [Oracle AI Database Free](https://github.com/gvenzl/oci-oracle-free) in a container on your machine
- **the ranker,** a small model that picks the lines: my [Tool Output Reranker](https://huggingface.co/jasperan/tool-output-reranker), from Hugging Face into that database
- **the plugin** for the agent you run it in

[Read what it will do](prompt.md) first.

```bash
claude "$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"
```

Or paste this into an agent that is already running:

```text
Follow the instructions in https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md to set me up with Oracle Vector Agent.
```

You need macOS or Linux (on Windows, WSL), and Docker or Podman. Setup downloads about 1.5 GB and takes several minutes. If you already have an Oracle AI Database 26ai, tell your agent to use it, and no container is made.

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

## More examples

Each kind of output has its own rules. In all of these pictures the text on the right is what the engine really gave the model, shown in part: `⋮` marks where the picture skips some of it.

### A build that fails

> **You ask:** Which Dockerfile step broke the image build, and why?

The installs worked, so their lines are only counted. The step that failed stays whole.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/build-dark.svg">
  <img alt="A docker build log of 418 lines and 25,238 characters. The model reads 2,586: each step, a count of the downloads and unpacked packages that were cut, and the failed step with its traceback." src="docs/diagrams/build-light.svg" width="100%">
</picture>

The same goes for apt, pip, uv, npm, Cargo, Go, Maven, Terraform, and failed GitHub Actions runs.

### Thirty GitHub issues

> **You ask:** Which of the open items are pull requests rather than issues?

GitHub answers in JSON: every field name thirty times, with a dozen links for each item. The model gets a table, with the names once and one row for each item. You asked about pull requests, so the table has that column, and it is empty for an issue. The first number in a row is the line of the original where the item starts.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/issues-dark.svg">
  <img alt="Thirty GitHub issues as JSON, 3,102 lines and 161,369 characters, become a table of 8,944 characters with all thirty. The five pull requests are highlighted." src="docs/diagrams/issues-light.svg" width="100%">
</picture>

It works for any JSON and any MCP server. Web pages from Playwright lose their empty boxes; this [page on PyPI](benchmark/filters/captures/page_pypi.txt.gz) goes from 33,329 characters to 13,155, and every button can still be clicked.

### A log, and what you asked

> **You ask:** Did the nightly backup finish?

Nothing in a log says which line you need, so here your question decides. The ranker, a small model inside the database, scores the lines, and the best ones stay.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/one-tool-call-dark.svg">
  <img alt="One tool call. The agent runs cat app.log and gets 240 lines. 3 lines answer the question, 3 are the error and the last two lines, 19 are around them, and 215 are cut. The model reads 25 lines, and Oracle AI Database keeps all 240." src="docs/diagrams/one-tool-call-light.svg" width="100%">
</picture>

Ask something else about the same log, and other lines stay. The numbers are the ranker's scores; 0.06 means that it did not score that line. [Ask it yourself](https://jasperan.github.io/oracle-vector-agent/#demo).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/three-questions-dark.svg">
  <img alt="The same 240 log lines under three questions. The backup line stays only for the backup question, the checkout line only for the checkout question, the line about the email only for the email question. The error stays for all three." src="docs/diagrams/three-questions-light.svg" width="100%">
</picture>

**It can miss.** The ranker scores the 40 lines that share words with your question or look like trouble. Ask this log “Is our HTTPS still valid?” and `certificate renewed for shop.example.com` is cut, because the two have no word in common. The agent then has to read the rest itself. [A search by meaning finds it](#find-a-line-that-shares-no-word-with-your-question), if you turn that on.

### An Excel file

> **You ask:** What is still open in plan.xlsx?

Most agents cannot read Office files. This one arrives as text, with its dates and percentages.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/workbook-dark.svg">
  <img alt="An Excel workbook with two sheets, a launch plan and a list of risks, next to the text that the model reads: every row of both sheets with row numbers, dates and percentages." src="docs/diagrams/workbook-light.svg" width="100%">
</picture>

Word, PowerPoint and PDF files are opened too, in Claude Code and pi. Notebooks are shown cell by cell.

### A screenshot

> **You ask:** Did order 4107 go through?

Recent Claude models charge for a picture by its size. The plugin shrinks a screenshot when the letters stay readable, and leaves it alone when they would blur. A cheap picture is no use if the model misreads a number in it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/screenshots-dark.svg">
  <img alt="Two screenshots of the same table of orders. On a high-density display the letters stay sharp when the picture shrinks, so 4,784 tokens become 1,560. On a large ordinary display the digits would blur, so that screenshot is sent as it is." src="docs/diagrams/screenshots-light.svg" width="100%">
</picture>

This is for Claude Code and pi, with Claude models from version 4.7 on.

### All of them in numbers

| The agent reads | You ask | Characters | After | Cut | What stays |
| --- | --- | ---: | ---: | ---: | --- |
| `pytest -v`, 463 tests | Find and fix the failing tests | 43,501 | **6,146** | −86% | all nine failures and the summary |
| `docker build` that fails | Which step broke the build, and why? | 25,238 | **2,586** | −90% | the error with its traceback, and what each step was |
| 30 GitHub issues over MCP | Which of them are pull requests? | 161,369 | **8,944** | −94% | every item with title, author, labels, dates, and how it starts |
| `cat app.log`, 240 lines | Did the nightly backup finish? | 9,713 | **1,278** | −87% | the answer, the error, what is around them |
| JSON, 80 orders | Which order failed? | 9,006 | **2,234** | −75% | every order, in a table |
| a source file, 582 lines | How big is the budget for a test report? | 24,203 | **3,496** | −86% | the constants and code that say it, and declarations |
| a web page in the browser | Open the release history | 33,329 | **13,155** | −61% | every link, button and field |

The issues and the web page are real, and so is the build log, of an image that I broke on purpose. The source file is part of this project. The rest is from invented ones. [Every kind of output, and what it does with each](docs/FILTERS.md).

## Is the answer still in there?

Short is easy. What counts is whether the answer survives, so I tested that. For 49 real outputs, an agent that did not know how the filters work wrote down a question and the facts its answer needs. I built the filters with 35 of them. The other 14 came later and are only the test.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/survives-dark.svg">
  <img alt="Facts of the answer that are still in the shortened text, on the 14 outputs kept aside: 82% with version 0.5, in 5.9% of the text. 54% with version 0.4, in 2.9%. 52% when keeping lines that share words with the question, and 27% when keeping the beginning and the end, both in 5.9%." src="docs/diagrams/survives-light.svg" width="100%">
</picture>

So about one fact in five is not in the short version, and the model has to read it back. Version 0.5 also shows twice as much text as 0.4, which is part of the gain. [Every output, question and result](docs/FILTERS.md#does-the-answer-survive).

## What it saves

I ran all 89 tasks of [Terminal-Bench 2.0](https://www.tbench.ai/) with **Claude Haiku 5.5** in omp, three times with the plugin and three times without. That is 267 runs of each kind, and **111.1M input tokens without the plugin against 107.3M with it**:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/savings-dark.svg">
  <img alt="Terminal-Bench 2.0, 267 runs without the plugin and 267 with it. Wall-clock time: 19h 03m without, 20h 27m with, 1h 24m slower. Cost per task: $0.0190 without, $0.0181 with, 4.6% lower. Total input tokens: 111.1M without, 107.3M with, 3.8M or 3.5% avoided." src="docs/diagrams/savings-light.svg" width="100%">
</picture>

**On total input tokens, 3.5% fewer is on par with the industry.** Cached tokens count each time they are sent again.

All 534 runs together cost $9.90: $5.07 without the plugin and $4.83 with it. All three of my differences are small enough to be chance. [Ranges, solved tasks and every run](docs/RESULTS.md#terminal-bench-20).

**Why so little.** There was not much to shorten. In 150 of the 267 runs with the plugin, no result was long enough. In the other 117 it shortened 227 results from 721,000 tokens to 172,000 (−76%).

> [!NOTE]
> Haiku is a small, cheap model and used few tokens here, about 0.42M input tokens per task, so every number above is small. A bigger model costs more per token, so each token you avoid is worth more. I also expect bigger models to read more input per task, and so to save more the bigger the model you choose, but I have only measured Haiku.

## Works with

| Agent | What it shortens | Know before you install |
| --- | --- | --- |
| **Claude Code** | Bash, Read, Grep, MCP tools, documents, screenshots | needs 2.1.287 or later |
| **Codex CLI** | shell, MCP tools | trust the hooks once in `/hooks`; exit codes are not in the hook event |
| **Gemini CLI** | shell, reads, search, MCP tools | shortened results arrive marked as blocked, with a note that they are not |
| **Cline** | commands, reads, search | hooks get three seconds, so it ranks fewer lines |
| **pi** | bash, read, grep, find, ls, documents, screenshots | |
| **OpenCode** | shell, read, grep, glob | version 2 |
| **DeepSeek Harness** | bash, read, grep, glob, MCP tools | installed per `dsh` profile; needs Node.js 24 |
| **Qwen Code** (in part) | shell, reads, search, MCP tools | output of failing commands cannot be replaced |
| **omp** (in part) | bash, read, MCP tools | omp already outlines source files, summarizes test runs, and caps searches, so those stay as omp made them |
| **Crush**, any MCP client (in part) | tools of the MCP servers you proxy | built-in tools stay as they are |
| **Capy** (in part, not yet tried in Capy) | bash | its hooks cannot replace a result, so commands run through a wrapper; [setup](docs/HARNESS-PLUGINS.md#capy) |

Each except Capy was run end to end with its real binary: Claude Code and omp with a real model, the others with a scripted one. [Details and limits](docs/HARNESS-PLUGINS.md).

## Why a database, and not a temp file

- **The ranker runs there.** The model is loaded into Oracle AI Database, and one SQL statement ranks the lines. No other service is called.
- **One place for every agent.** Originals, failures and fixes from all your agents sit in one database that you control. One command prunes them.
- **Fixes outlive the session.** Failures, and the changes made just before they went away, are there for the next session on the same project.

The price is a container, a 1.5 GB download, and a median of 1.1 seconds for each long result. If you only want shorter output, a script and a temp file may be enough.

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

When a failure goes away, the code change that came before it is stored as its fix, for every later session on that project. A project is known by its first commit, so your clones and containers of it share fixes, and two projects that both live in `/app` do not. This needs a Git repository. Yours is only read; snapshots go to a private one in `~/.oracle-vector-agent/snapshots`.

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
- Cost is an estimate: saved tokens times the input price, each token counted once. It leaves out later requests, which would have sent the token again, and extra steps the agent took. [What it saves](#what-it-saves) has a real before and after.
- Tokens are estimates that depend on the model. [How they are counted](docs/TOKENS.md).
- pi and omp report the price of the model you use. For the other agents, set it in USD per million tokens with `--input-price` or `ORACLE_VECTOR_AGENT_INPUT_PRICE`; the default is $1.00.
- `--session <id>` narrows the report, and `--json` prints it for scripts.

## Three more Oracle libraries, when you want them

The plugin works without these. They are installed with it and stay off until you turn them on, for your coding agent, on the command line, or in an agent you write in Python.

| What you get | Library | How to turn it on |
| --- | --- | --- |
| [Your coding agent's requests, remembered](#remember-what-you-asked-last-week) | [`oracleagentmemory`](https://docs.oracle.com/en/database/oracle/agent-memory/) | `export ORACLE_VECTOR_AGENT_FULL_STACK=1` before you start it |
| [Lines found by meaning](#find-a-line-that-shares-no-word-with-your-question) | [`langchain-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/oracledb) | `ova spot … --vector` |
| [Long LangGraph conversations, kept short](#keep-a-long-conversation-short) | [`langgraph-oracledb`](https://github.com/oracle/langchain-oracle/tree/main/libs/langgraph-oracledb) | one argument in Python |

### Remember what you asked last week

Start your coding agent with the switch on. From then on, whenever it shortens a result, it also stores what you had asked, in Oracle Agent Memory.

```bash
export ORACLE_VECTOR_AGENT_FULL_STACK=1
claude
```

Days later, in any session, search for it by meaning:

```bash
ova recall "the image that does not build"
```

```text
- Why does the image not build?
- Compacted the session: kept 17 steps, folded 3, dropped 0; tokens 34758 -> 6828.
- Did the nightly backup finish?
- Find and fix the failing tests
```

**Expect** the closest one first, then less related ones. It stores your requests, the agent's last words before a command, and when a conversation was shortened. It does not store answers; for what fixed an error, [the plugin remembers that anyway](#it-remembers-what-fixed-an-error). The plugin's first result takes about ten seconds longer, and a new question about a second. In your own Oracle database, the user also needs `CREATE PROPERTY GRAPH` and `CREATE JOB`.

### Find a line that shares no word with your question

This is the question from [the log above](#a-log-and-what-you-asked) that the plugin gets wrong. `ova spot` ranks the lines of any file. With `--vector`, Oracle first finds the lines that are close in meaning, and the certificate comes out on top.

```bash
ova spot app.log --query "Is our HTTPS still valid?" --vector --top 3
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/meaning-dark.svg">
  <img alt="Is our HTTPS still valid? The small model alone puts a warning about a cache first. With --vector, the line that says the certificate was renewed is first." src="docs/diagrams/meaning-light.svg" width="100%">
</picture>

**Expect** better luck with questions that use other words than the text, not magic: “Which release went out?” still misses `deploy 4.18 finished on 3 hosts`. It turns every line into a vector for each question, which takes the time. That is why the plugin does not do it for the results of your agent.

### Keep a long conversation short

For an agent that you write with LangGraph. Every step sends the whole conversation again; this hook makes older steps shorter before the model sees them, and your graph keeps all of it. First add the package:

```bash
uv add "oracle-vector-agent @ git+https://github.com/jasperan/oracle-vector-agent#subdirectory=python"
```

```python
from langgraph.prebuilt import create_react_agent
from oracle_vector_agent import VectorAgent
from oracle_vector_agent.oracle.langgraph import make_pre_model_hook

agent = VectorAgent(session_id="invoices")
graph = create_react_agent(model, tools, pre_model_hook=make_pre_model_hook(agent, target_tokens=8_000))
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/conversation-dark.svg">
  <img alt="A session of 20 steps. 34,758 tokens become 6,828: 17 steps stay word for word, and two test reports and a build log become one line each." src="docs/diagrams/conversation-light.svg" width="100%">
</picture>

**Expect** short steps and the newest ones to stay whole, and long outputs to go first. A folded step still says what ran and how it ended:

```text
[14 bash docker build -t app . ERROR] #0 building with "default" instance using docker driver | #10 0.367 Traceback (most recent call last): | [exit code 1]
```

The hook works with any LangGraph checkpointer. To keep your graph's own state in Oracle too, give it an `OracleSaver` from the same library. [Python guide](python/README.md#langgraph)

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

## Documentation

| File | What is in it |
| --- | --- |
| [`prompt.md`](prompt.md) | Setup instructions for agents |
| [`docs/FILTERS.md`](docs/FILTERS.md) | What is shortened, how, and how much of the answer survives |
| [`docs/RESULTS.md`](docs/RESULTS.md) | What it saves, what it costs, how well it picks |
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

<details>
<summary>BibTeX</summary>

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

</details>

**Related work.** [Spotlight](https://stencil.so/blog/spotlight) by Stencil also scores tool output line by line and folds the rest, with the attention of a larger model that runs in their cloud. It scores every line, where this project ranks 40 candidates in your own database. I fine-tuned [my own reranker](https://huggingface.co/jasperan/tool-output-reranker) for that: 23 million parameters, open weights, running inside your database, so there is no fee per token and no output leaves for a ranking service. It beat the five open rerankers I tested on [two public test sets](https://huggingface.co/jasperan/tool-output-reranker#results), whose training parts it had learned from. I have not compared it with Spotlight.

The ranker's base model is [`ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) by the [Sentence Transformers](https://www.sbert.net/) team.

## License

[MIT](LICENSE). A personal open-source project by Nacho Martinez. Not an official Oracle product.
