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

<sub>Both pictures use the stock 6-layer model. The default ranker keeps the same answers, and 7 to 8 more lines for each question.</sub>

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

The default ranker is **[jasperan/tool-output-reranker](https://huggingface.co/jasperan/tool-output-reranker)**, a small cross-encoder fine-tuned for exactly this job: picking the lines of a tool result that answer a question. Setup downloads it from Hugging Face at a fixed version and loads it into your database.

It has 23 million parameters, and on tool output it orders lines better than every general reranker we tried, up to 25 times its size ([comparison](https://huggingface.co/jasperan/tool-output-reranker#results)). It owes that to two open datasets:

- **[Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench)**, an outstanding dataset by Ádám Kovács and KR Labs. They ran real tool calls on real repositories, marked the lines that answer each question, and checked the test set by hand.
- **[SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus)** by Yuhang Wang and co-authors: 22,609 tool results from real agent sessions, labelled line by line, with the conversation around them. It taught the ranker how agents really ask.

Both teams gave their work away under Apache-2.0. Read about [Squeez](https://arxiv.org/abs/2604.04979) and [SWE-Pruner Pro](https://arxiv.org/abs/2607.18213), and [cite them](#credits) if you build on this.

To use only the ranker, in your own SQL, one command loads it into a new local container, or with `--dsn` into your database:

```bash
uv run https://huggingface.co/jasperan/tool-output-reranker/resolve/main/install.py
```

**It can learn from your work, too.** When your agent opens a file again to see lines that were cut, that may have been a wrong cut, and it is noted in your database. This is on by default. Once there are 200 of them, one command trains a new ranker on them:

```bash
~/.oracle-vector-agent/bin/oracle-vector-agent ranker train
```

It starts from the latest version on Hugging Face, trains on your machine, and loads the result into your database. It switches only if the new ranker finds more of what you missed and is no worse on public examples. Nothing is trained unless you ask, and nothing is uploaded. [Details and how to turn it off](docs/PLUGIN-ORACLE.md#train-on-your-own-misses).

Do not expect a gain yet. We tried it on real past sessions of one developer, once with the lines the agent opened again and once with 360 outputs labelled by a strong model. Neither gave a better ranker, so nothing was switched. On that work, mostly documents and scripts, the default ranker too is only somewhat better than chance, far from its score on public data. [What we measured, and why](docs/PLUGIN-ORACLE.md#what-real-sessions-showed).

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

Share of the marked lines that reach the model, and the size of what is shown, on held-out results that the engine shortens: about 460 from [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench), with specific questions, and about 270 from [SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus), with the questions of real sessions.

| Ranker, same engine | Squeez: kept | size | SWE-Pruner Pro: kept | size |
| --- | ---: | ---: | ---: | ---: |
| Stock 12-layer model (default in 0.3) | 58.8% | 19.3% | 45.5% | 26.6% |
| Tool Output Reranker v1 | 67.4% | 21.1% | 53.1% | 38.1% |
| [Tool Output Reranker](https://huggingface.co/jasperan/tool-output-reranker) v2 (default) | **67.8%** | 21.1% | **61.2%** | 36.3% |

Ranking a long result inside Oracle AI Database takes a median of 1.1 s on a busy machine, as with v1. The ranker was trained on other examples of the same two datasets, so your own results may differ: on 108 results from one developer's private sessions the engine keeps 29% of the needed lines in 24% of the space.

### Time per result

Measured with version 0.3.0 from hook start to answer, database on the same busy machine (load average about 100 on 30 cores), median of nine:

| Result | Size | Shortened to | Time |
| --- | ---: | ---: | ---: |
| `pytest -q`, 81 tests | 2,545 chars | 455 chars (−82%) | 0.38 s |
| `cat app.log`, 160 lines | 6,797 chars | 409 chars (−94%) | 1.63 s |
| 20 short lines | under 800 chars | untouched | 0.11 s |

### How long a token is

Token counts are estimates from the length of the text. The usual 4 characters per token is far off for tool output, so the sizes were measured on 13,519 replies in 826 real omp sessions, against the input the providers reported:

| Models | Characters per token | Median error | Error at 4 |
| --- | ---: | ---: | ---: |
| Claude | 2.2 | 8–12% | 44–47% |
| GPT | 3.4 | 8% | 15% |
| DeepSeek | 3.3 | 10–11% | 10–22% |

Other models still count 4. [Data, method, and limits](docs/TOKENS.md).

### Built-in benchmark

`oracle-vector-agent bench` checks that the evidence each case needs survives.

| Case | Tokens | Reduction | Evidence kept |
| --- | ---: | ---: | ---: |
| Test report | 1,191 → 191 | 84% | 100% |
| Service log | 1,556 → 137 | 91% | 100% |
| JSON response | 3,170 → 78 | 98% | 100% |
| Documentation | 1,891 → 381 | 80% | 100% |
| Source file | 1,514 → 544 | 64% | 100% |
| Conversation | 927 → 218 | 76% | 100% |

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

ova ranker train                             # fine-tune the ranker on what your agents missed
ova ranker export --out misses.jsonl         # only write those misses to a file
ova ranker compare MY_MODEL --examples held-out.jsonl --use-if-better
ova ranker use TOOL_OUTPUT_RANKER_V2         # switch by hand
```

**Coming from an earlier version?** Your config names the old ranking model. It keeps working, but the engine now shows it lines in a form that only the new one was trained on. `ova ranker use TOOL_OUTPUT_RANKER_V2` loads the new default and switches to it. If you connect with `ORACLE_VECTOR_AGENT_DSN` and no config file, run `ova up` instead.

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
- Tokens are estimates that depend on the model. [How they are counted](docs/TOKENS.md).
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

- `TOOL_OUTPUT_RANKER_V2`: [`jasperan/tool-output-reranker`](https://huggingface.co/jasperan/tool-output-reranker) reranker, fine-tuned on Squeez and SWE-Pruner Pro from [`cross-encoder/ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (24 MB ONNX, 8-bit, Apache-2.0).
- `ALL_MINILM_L6_V2`: [`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) embedding (90.7 MB ONNX, 384 dimensions, Apache-2.0).

Optional stock rerankers: `MS_MARCO_MINILM_L_6_V2` (the base of the default one), and two that are slower per line: `MS_MARCO_MINILM_L_12_V2` ([`cross-encoder/ms-marco-MiniLM-L-12-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L12-v2), 134.3 MB, Apache-2.0) and `MS_MARCO_ELECTRA_BASE` ([`cross-encoder/ms-marco-electra-base`](https://huggingface.co/cross-encoder/ms-marco-electra-base), 438.8 MB, Apache-2.0). Load it with `onnx2oracle` and switch with `ova ranker use`.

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

Its base model is [`ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) by the [Sentence Transformers](https://www.sbert.net/) team.

## License

[MIT](LICENSE)
