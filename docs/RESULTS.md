# What it saves, and how well it picks

The numbers behind the [README](../README.md#what-it-saves). Whether the answer survives is measured in [FILTERS.md](FILTERS.md#does-the-answer-survive).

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
