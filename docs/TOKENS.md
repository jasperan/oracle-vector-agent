# Counting tokens

Every token count in `ova stats`, the status bar, and the database is an estimate: characters divided by a size that depends on the model. This page says where the sizes come from and how far off they are.

| Model name contains | Characters per token |
| --- | ---: |
| `claude` | 2.2 |
| `gpt` | 3.4 |
| `deepseek` | 3.3 |
| anything else, or no name | 4 |

The sizes are in [`tokens.py`](../python/src/oracle_vector_agent/tokens.py). Up to 25 December 2026 the engine took 4 for every model, which counted about half of the tokens a Claude model saves.

Only counts and savings depend on them. What is shortened, and by how much, is decided in characters. The exception is [compaction](PLUGIN-ORACLE.md#compacting-a-conversation), whose target is in tokens.

## Where the model name comes from

| Agent | Name |
| --- | --- |
| pi, omp | the model in use |
| Claude Code | always counted as Claude |
| Codex CLI, Gemini CLI, Qwen Code | the hook event, if it names one |
| OpenCode, Cline, MCP proxy | not known, so 4 |

In Python, pass `model="..."` to `shape`, `read_artifact`, `compact`, or `make_pre_model_hook`. Text that is read back without a model name counts like the cut it takes back.

## How the sizes were measured

**Data.** 826 omp session logs of one developer, changed in the 7 days before 25 December 2026, with records from 24 November on. They are mostly coding sessions: source code, command output, and search results. No public dataset was used, and the logs are not published because they hold private work.

**Method.** Providers report how many tokens each request held. When only tool results came between two replies, the growth is the size of those results:

```text
tokens added = input of this reply - input of the reply before - output of the reply before
```

Input includes cache reads and writes. A reply counts if both replies used the same model, nothing else was recorded in between (a prompt, an injected message, an image, a compaction), and the results held 2,000 to 200,000 characters. That left 13,519 samples. Per model, the 5% at either end are left out, and the rest are fitted by least squares, weighted by one over the characters:

```text
tokens added = overhead * number of results + characters / characters per token
```

**Result.** Errors are the median difference from what the provider reported. *Held out* fits on every other session and tries the result on the rest.

| Model | Samples | Sessions | Chars per token | Overhead per result | Error at 4 | Error in the engine | Error held out |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| deepseek-v4.1-flash | 5,491 | 243 | 3.30 | 42 | 22% | 10% | 10% |
| claude-opus-5-5 | 2,840 | 217 | 2.24 | 48 | 46% | 12% | 11% |
| claude-opus-5-6 | 2,778 | 306 | 2.08 | -16 | 47% | 8% | 9% |
| gpt-6.3-astra | 694 | 7 | 3.45 | 13 | 15% | 8% | - |
| claude-fable-5-2 | 308 | 6 | 2.48 | 97 | 44% | 9% | 8% |
| deepseek-v4-pro | 60 | 4 | 3.87 | 65 | 10% | 11% | - |

The engine uses one rounded size per family and leaves out the overhead, which a shortened result has too.

**Repeat it** with your own omp logs. It prints totals only and sends nothing anywhere:

```bash
cd python
uv run training/measure_tokens.py --days 7
```

## What it does to the savings

The same 19 omp sessions from 24 and 25 December 2026, with 134 shortened results, 25 reads of an original, and $114.77 of reported cost:

| | At 4 | Per model |
| --- | ---: | ---: |
| Saved on the first request after a result | $2.12 | $3.80 |
| Saved on later requests, from the cache | $1.69 | $2.88 |
| Reading originals back | -$0.67 | -$1.19 |
| **Net** | **$3.14** | **$5.49** |
| **Share of the cost without the engine** | **2.7%** | **4.6%** |

These are estimates, not a run with and one without. They were worked out from the session logs by [omp-agent-sim](https://github.com/jasperan/omp-agent-sim/blob/main/docs/savings.md), which follows every later request. `ova stats` sees tool results only, so it counts each saved token once, as uncached input. For a real before and after, see [Measured results](../README.md#what-it-saves-and-what-it-costs).

## Limits

- One developer's sessions. Other languages and other kinds of output can differ by more than the errors above.
- GPT and Claude Fable were measured in 7 and 6 sessions only. Gemini and Qwen were not measured.
- Events recorded before this change keep their old counts, so totals over all sessions mix both.
