# What it saves, and how well it picks

The numbers behind the [README](../README.md#what-it-saves). Whether the answer survives is measured in [FILTERS.md](FILTERS.md#does-the-answer-survive).

## Terminal-Bench 2.0

[Terminal-Bench 2.0](https://www.tbench.ai/) has 89 tasks in a terminal: compile old code, repair a database, train a small model. I ran each one three times with the plugin and three times without, 534 runs, with [omp](https://omp.sh) and Claude Haiku 5.5.

**The model read less new text, and I could not show that the bill or the success rate changed.**

| Average per task | Without | With | Change (95% interval) |
| --- | ---: | ---: | ---: |
| Solved | 66.7% (178 of 267) | 63.7% (170 of 267) | −3.0 points (−7.5 to +1.5), unclear |
| Cost, USD | 0.0190 | 0.0181 | −4.6% (−10.0 to +1.7), unclear |
| Requests to the model | 13.13 | 13.25 | +0.9% (−4.4 to +6.8), unclear |
| Time, seconds | 257 | 276 | +7.3% (−5.5 to +22.3), unclear |

And every token those runs used:

| Tokens in all 267 runs | Without | With | Saved | Change (95% interval) |
| --- | ---: | ---: | ---: | ---: |
| New input | 7.78 M | 6.89 M | 0.88 M | **−11.4%** (−17.5 to −4.3) |
| Cached input, read again | 103.36 M | 100.40 M | 2.95 M | −2.9% (−9.7 to +5.1), unclear |
| All input | 111.14 M | 107.30 M | 3.84 M | −3.5% (−10.0 to +4.2), unclear |
| Output | 4.95 M | 4.77 M | 0.19 M | −3.8% (−12.2 to +6.1), unclear |
| All tokens | 116.09 M | 112.07 M | 4.02 M | −3.5% (−10.0 to +4.1), unclear |
| Cost, USD | 5.066 | 4.831 | 0.234 | −4.6% (−10.0 to +1.7), unclear |

Only new input is clearly lower. For the others the interval includes zero, so the saving may be chance. New input is what the model reads for the first time; cached input is the conversation sent again with every step, which costs much less per token.

**Why so little.** There was not much to shorten. In 150 of the 267 runs with the plugin, no result was long enough. In the other 117 it shortened 227 results from 721,000 tokens to 172,000 (−76%). But most of what these tasks cost is the model's own writing and the conversation that is sent again with every step, and omp already shortens some output itself.

**Did shortening cost it solved tasks?** I see no sign of that, but I cannot rule out a small loss. Where the plugin shortened nothing, both agents are the same, and those runs also solved fewer: 64.7%, against 67.1% for the same tasks without it. Where it did shorten, it was 62.4% against 66.1%.

<details>
<summary>How I ran it</summary>

- 28 December 2026, version 0.5.0, [Harbor](https://github.com/harbor-framework/harbor) 0.31.0, omp 19.8.15, thinking level medium, ten runs at a time on a shared machine, both kinds mixed.
- The number of passes was fixed before the first result. Time limits are the benchmark's own, and no run was repeated or left out. 23 runs hit their time limit, 11 without the plugin and 12 with it.
- For 8 runs, 4 of each kind, the benchmark's own check ran out of time. They count as not solved. Six of them are all the runs of one task, `mailman`.
- Every task counts the same. The intervals come from drawing whole tasks again, 10,000 times.
- All containers shared one database. Version 0.5.0 knew a project by its path, and every task lives in `/app`, so the [launcher](../benchmark/terminal_bench/isolated.py) made each container a project of its own. No run could see the results or fixes of another.
- Cost is what omp computes from the token counts and its price list.

[Every run](../benchmark/terminal_bench/rows.jsonl) and [the scripts](../benchmark/terminal_bench). `python benchmark/terminal_bench/report.py show benchmark/terminal_bench/rows.jsonl` prints the table.

</details>

## Nine bugs in an invoicing project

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

Measured on 26 December 2026 with version 0.4.0 and its default ranker, Tool Output Reranker v2, on a busy machine. The provider refused many requests that day; the time spent waiting for it is left out. This replaces earlier rounds of 5 and 6 runs with older rankers, which gave 47% cheaper for the first row and 10% more expensive for short files. It is still one model on one small project, so measure on your own. The tasks, the script and every run are in [`benchmark`](../benchmark).

## How well it picks

Share of the marked lines that reach the model, and the size of what is shown, on held-out results that the engine shortens: about 460 from [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench), with specific questions, and about 270 from [SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus), with the questions of real sessions.

| Ranker, same engine | Squeez: kept | size | SWE-Pruner Pro: kept | size |
| --- | ---: | ---: | ---: | ---: |
| Stock 12-layer model (default in 0.3) | 58.8% | 19.3% | 45.5% | 26.6% |
| Tool Output Reranker v1 | 67.4% | 21.1% | 53.1% | 38.1% |
| [Tool Output Reranker](https://huggingface.co/jasperan/tool-output-reranker) v2 (default) | **67.8%** | 21.1% | **61.2%** | 36.3% |

The ranker was trained on other examples of these two datasets, so expect less elsewhere. On 108 results from my own private sessions, mostly documents and scripts, the engine keeps 29% of the needed lines in 24% of the space. That is only a little better than chance. [What I measured, and why](PLUGIN-ORACLE.md#what-real-sessions-showed).

Ranking a long result inside Oracle AI Database takes a median of 1.1 s on a busy machine.
