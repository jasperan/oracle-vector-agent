# Engine and database

How the Python package shapes a tool result, and what it keeps in Oracle AI Database 26ai. For the coding agent side, see [`HARNESS-PLUGINS.md`](HARNESS-PLUGINS.md).

## Shaping a result

`shaping/shape.py` takes one tool result and the current request, and returns either the original text or a shorter version.

1. **Decide whether to act.** These pass through unchanged:
   - results under 800 characters, or under 20 lines and 4,000 characters;
   - file reads up to 6,000 characters and 160 lines, because edits need exact text (`.log`, `.out`, and `.err` files are not edited, so they do not count);
   - line ranges the model asked for itself, up to 20,000 characters, also in the shell (`sed -n 1,40p a.py`, `head -40 b.py`);
   - unclassified text under 2,400 characters;
   - anything that would shrink by less than 8%.
2. **Unpack it.** JSON around a text, encoded files, and the job name on every line of a CI log come off first (`envelope.py`), and PDF and Office files are opened (`documents.py`). Installs, web pages, notebooks, and listings have a form of their own: [What gets shortened, and how](FILTERS.md).
3. **Classify it** (`classification.py`). Rules only, no model call: test report, structured data, source, documentation, search output, diff, log, or plain text. A shell command counts as a file read only when the program that prints is a reader such as `cat` or `sed`, so `python app.py | tail` is program output.
4. **Score the lines.** `signals.py` finds failures, warnings, and words from the question. Up to 40 of the best lines, never two in a row, then go to the cross-encoder in the database, each together with the line before and after it. Neighbors of a ranked line inherit 85% of its score. A line's final score is three quarters ranker and one quarter signals; without a ranker, the signals decide alone.

   The question starts with what the agent is after right now: the description of the call, then the end of its last message, then your request. The ranker reads about 64 tokens of it, so the order matters.
5. **Select** (`selection.py`). Required lines first (failures, summaries, exit status), then the best remaining lines with a little context, up to a character budget that grows with the input.

   | Family | Always kept | Budget in characters |
   | --- | --- | --- |
   | Test report | failures, summary, exit status | 1,100 + 450 per failure, at most 9,000 |
   | Structured data | fields outside the rows, columns the question names | 3,000 to 8,000 |
   | Source | bodies the question names, then the best-ranked passages (up to 60% of the budget), then declarations | 1,500 to 6,000 |
   | Documentation | headings, best sections | 1,350 to 5,000 |
   | Log | strongest failures, last lines, exit status | 1,000 to 3,000 |
   | Search | file headers, first lines | 1,250 to 5,000 |
   | Diff | file and hunk headers | 1,300 to 8,000 |
   | Text | first and last lines, strongest failures, exit status | 1,250 to 6,000 |

6. **Store, then render** (`structured.py`, `selection.py`). The original is committed to Oracle first. If that fails, `shape` raises and the caller keeps the original result. Omitted runs become `… [lines 9-80 omitted: 71 INFO, 1 WARN]`, and the last line is `Full output: local://<id>.log:1-N`. One-line JSON is stored indented, so its parts can be read by line.

## Comparing checks

`shaping/checks.py` reads the results of pytest, unittest, `go test`, `cargo test`, Jest, Vitest, `node --test`, tsc, mypy, ruff, ESLint, rustc, `go build`, and `go vet`. It covers short output too, which is not shaped. When the same check ran before in this checkout, `progress.py` puts a note above the output: which failures are gone, new, or unchanged, and how many files changed in between.

- The note adds to the output. A failure that is still there is always shown again.
- A run of selected tests speaks only for those tests. A run that stopped early (`-x`, `--bail`) never claims that a failure is gone.
- Output that may be incomplete, such as `pytest | grep FAILED`, is not compared.

When a failure goes away, the code change between the two runs is stored as its fix. If the same failure comes back in any session on the same project, the note shows that change. Changes to more than 12 files are not stored, because they do not say what fixed anything. Values that look like passwords, tokens, or keys are replaced with `[redacted]`, which can miss some.

A project is known by the first commit of its main line, which every clone and worktree shares. A checkout is known by that commit, its path and a random id in `~/.oracle-vector-agent/id`. So containers that share a database and a path such as `/app` see each other's fixes only if they hold the same repository, and never each other's last run. A repository without commits, a shallow clone, and one with so many commits that finding the first takes over a second are known by the id and the path. Records from version 0.5.0 and earlier, which used only the path, move to the new names the next time a check runs in a checkout that has its snapshots.

To see what changed, `workspace.py` keeps snapshots of the working tree in a private Git repository in `~/.oracle-vector-agent/snapshots`. It never writes to your repository, and it skips files that Git ignores. Outside a Git repository, runs are not compared.

## Compacting a conversation

`compaction.py` splits a conversation into steps. A step is one message, or an assistant message together with the results of its tool calls, so a call is never separated from its result.

- System messages and the latest user message always stay.
- The newest steps stay while they fit in 60% of the target, at most eight of them and at least one.
- The others compete on relevance to the request, recency, and importance (failures and edits count more), per token. Each stays whole, becomes one line in a ledger, or is dropped.

`make_pre_model_hook` plugs this into LangGraph. The coding agent adapters do not use it: agents compact their own history.

## Database objects

`up` and `setup` create five tables, and add missing columns to tables of an earlier version. [`schema.py`](../python/src/oracle_vector_agent/oracle/schema.py) has the exact definitions.

| Table | Holds |
| --- | --- |
| `VECTOR_AGENT_ARTIFACTS` | original tool output as a `CLOB`, behind `local://` references |
| `VECTOR_AGENT_EVENTS` | tokens before and after, tool, command, project, question, shown lines, and ranker of each call; omitted lines the model read back or opened again |
| `VECTOR_AGENT_RUNS` | failures of the last run of each check, per checkout |
| `VECTOR_AGENT_FIXES` | code changes that made a failure go away, per project |
| `VECTOR_AGENT_COMPACTIONS` | token counts and a summary of each compaction |

Nothing is deleted automatically. `oracle-vector-agent prune --days 30` deletes older output, commands, questions, check runs, fixes, and snapshots. Token counts stay, so `oracle-vector-agent stats` keeps its totals.

Optional parts create their own tables the first time you use them: `OracleVS` (`VECTOR_AGENT_ITEMS`), Oracle Agent Memory, and the LangGraph checkpointer and store.

## Models

The default ranker comes from Hugging Face at a fixed commit, as a ready ONNX file, so a new upload changes no existing setup. The other models are converted and loaded with [`onnx2oracle`](https://github.com/jasperan/onnx2oracle), which needs a WordPiece tokenizer.

| Name in Oracle | Source | Task | Size | License |
| --- | --- | --- | ---: | --- |
| `TOOL_OUTPUT_RANKER_V2` | [`jasperan/tool-output-reranker`](https://huggingface.co/jasperan/tool-output-reranker) | ranking (default) | 24 MB | Apache-2.0 |
| `TOOL_OUTPUT_RANKER` | the same, `v1.1` | ranking (first version) | 91 MB | Apache-2.0 |
| `MS_MARCO_MINILM_L_6_V2` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | ranking (optional; base of the default) | 91 MB | Apache-2.0 |
| `MS_MARCO_MINILM_L_12_V2` | `cross-encoder/ms-marco-MiniLM-L-12-v2` | ranking (optional; default before 0.4) | 134.3 MB | Apache-2.0 |
| `ALL_MINILM_L6_V2` | `sentence-transformers/all-MiniLM-L6-v2` | embeddings, 384 dimensions | 90.7 MB | Apache-2.0 |
| `MS_MARCO_ELECTRA_BASE` | `cross-encoder/ms-marco-electra-base` | ranking (optional) | 438.8 MB | Apache-2.0 |

### Which ranker keeps the right lines

These are the measurements from when version 0.4 was built, with the ranker's first version and the line selection of that time. [Current results](RESULTS.md#how-well-it-picks) are in their own page, and the ranker alone is compared with other models on [its model card](https://huggingface.co/jasperan/tool-output-reranker#results).

Measured on the 464 examples of the [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench) test split ([paper](https://arxiv.org/abs/2604.04979)) that the engine shortens. Each has tool output from a coding task and the lines that answer a question marked.

| Engine and ranker | Marked lines kept | At least one kept | Size after | Ranking time |
| --- | ---: | ---: | ---: | ---: |
| 0.3, `MS_MARCO_MINILM_L_12_V2` | 48.5% | 73.4% | 19.4% | 1,477 ms |
| 0.4, `MS_MARCO_MINILM_L_12_V2` | 52.1% | 78.2% | 20.4% | 1,360 ms |
| 0.4, `MS_MARCO_MINILM_L_6_V2` | 53.6% | 79.3% | 20.7% | 894 ms |
| 0.4, `TOOL_OUTPUT_RANKER` | **60.0%** | **84.1%** | 21.0% | **883 ms** |

Quality was computed outside the database with the same weights; `ranker compare` inside it gave 53.8% for `MS_MARCO_MINILM_L_12_V2` and 62.4% for `TOOL_OUTPUT_RANKER`. Ranking time is the median of 12 long results in the database, on a busy machine. Whole-file source reads now need the ranker too, which 0.3 did not use for them; that adds about a second on long files.

### Train on your own misses

**What is collected.** Every cut is stored with its question and the lines that were shown. When the agent then reads the same file and gets lines that had been omitted, those lines are a miss. `misses.py` finds them by comparing the text, so it does not matter which command the agent used. It leaves out:

- more than 60 lines at once: that is browsing;
- places that changed since the cut: the agent is looking at its own edit;
- lines that occur more than once, such as repeated log messages, unless a unique one is next to them.

It is a guess, not proof: an agent can open lines again for other reasons. Collection is on by default and stays in your database. `ORACLE_VECTOR_AGENT_LEARN=0` turns it off, and `prune` deletes what is there. Misses are recognized while the agent's session runs; output from before version 0.4 has none.

**Training.** `oracle-vector-agent ranker train`, when you ask for it (`--examples FILE` adds your own examples, in the format of `ranker export`):

1. takes the misses, and sets every fifth aside for the test;
2. downloads the latest [`jasperan/tool-output-reranker`](https://huggingface.co/jasperan/tool-output-reranker) and trains it on your misses, mixed with 1,500 examples of [the public datasets](#how-the-default-was-trained) so that it does not forget them;
3. loads the result next to the current ranker, under its own name;
4. compares the two inside Oracle, and switches only if the new one finds more of the misses that were set aside, is no worse on public examples, and does not show over 5% more. Otherwise it removes the new one.

The public examples matter: the current ranker missed your misses by definition, so almost any other ranker looks better on them.

It needs 200 misses (`--minimum` changes that) and downloads about 3 GB for PyTorch and 1.6 GB of examples the first time. With 224 misses the whole command took 13 minutes on a machine with an NVIDIA A10, most of it the comparison. About 3 GB of free GPU memory is enough. It trains without a GPU too, but expect well over an hour. The model is trained on your tool output, so treat it as private: nothing uploads it. `ranker use TOOL_OUTPUT_RANKER_V2` goes back. It is stored in full precision, so it ranks slower than the default, which has 8-bit weights.

#### What real sessions showed

Both experiments used the first version of the ranker, `TOOL_OUTPUT_RANKER`, and the line selection of that time.

**Lines the agent opened again.** I rebuilt 305 examples from my own past omp sessions: a file or an output that omp had shown shortened, and the lines the agent then opened. About 95% come from omp's own outlines, not from cuts by this engine. The newest quarter of the examples was held out.

| Ranker | Lines kept, 75 held-out examples | Lines kept, public examples | Size of the held-out results |
| --- | ---: | ---: | ---: |
| `TOOL_OUTPUT_RANKER` | 17.9% | 62.7% | 16.1% |
| trained on 226 of them | 16.7% | 62.8% | 16.1% |

The new ranker was rejected. The larger finding is that the default does no better than chance on these lines: it keeps about the same share of them as of the text as a whole. Given one line the agent opened and one it did not, it scores the opened one higher 49% of the time, against 89% on Squeez. The stock 6-layer ranker manages 54%. With the agent's stated reason for opening the file again as the question, the default gets 52%.

So a reopened range is weak evidence of a wrong cut, at least after an outline: the agent often just reads on. Only about 20 examples were shell output or cuts by this engine, too few to say whether those teach more. This is why a new ranker has to win a held-out comparison before it is used.

**Labelled outputs.** So I took 424 shell outputs and file reads from my own sessions, each with the question the ranker would have seen, and Claude Opus marked the lines the agent needed. 40 outputs were labelled twice, by separate agents: they agreed on whether specific lines were needed in 37, and in the 27 where both marked lines, those overlapped at F1 0.86 (chance: 0.26). That shows consistent labels, not correct ones; no person has checked them. In 360 outputs specific lines were needed, 61 were needed almost whole, and 3 not at all. The newest 108 of the 360 were held out.

| In the whole engine, 108 held-out outputs | Needed lines kept | Size |
| --- | ---: | ---: |
| random ranker | 20.7% | 23.8% |
| `TOOL_OUTPUT_RANKER` | 24.3% | 23.8% |
| trained on the other 252 | 23.8% | 23.7% |
| perfect ranker, which knows the labels | 37.7% | 21.8% |

- **The ranker is weak on this work.** It puts a needed line above another one 55% of the time; preferring longer lines does it 60% of the time. The question is part of the reason: with a clear one, written by the labeller after seeing the output, the ranker reaches 60% too.
- **The engine limits what any ranker can do.** Even perfect scores keep 38% of the needed lines, most likely because much of the space goes to structure, such as signatures, headings, and the first and last lines. More training data alone cannot fix that.

**What changed since.** The engine now gives most of the space to the passages the ranker rates best, which raises that limit from 37.7% to 44.0%. The ranker's second version sees four lines on each side of a line and the heading or block it stands under. On the same 108 outputs the engine now keeps 28.8% of the needed lines, at the same size.

This is my own work, mostly on documents, scripts, and videos. The labels are not published, because they contain private tool output.

### How the default was trained

On 10,508 examples of [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench) and 14,008 of [SWE-Pruner Pro](https://huggingface.co/datasets/ayanami-kitasan/swe-pruner-pro-training-corpus), in under three hours on a shared NVIDIA A10. The [model card](https://huggingface.co/jasperan/tool-output-reranker#training) says how the examples were chosen:

```bash
cd python
uv run --with 'torch==2.6.0' --with 'transformers<5' training/train_ranker.py --out ~/ova-ranker
```

The model learns the form in which `line_view` in `shaping/shape.py` shows a line. Changing that function needs a newly trained model.

To release a new version: upload it with its ONNX file to the Hugging Face repository under a new tag, then add it to `MODEL_PRESETS` in `setup.py` under a **new** Oracle name, such as `TOOL_OUTPUT_RANKER_V3`, with the commit of the upload. Setup skips names a database already has.

### How ranking runs

Ranking is one SQL statement per result: the candidate lines travel as a JSON array, `JSON_TABLE` unpacks them, and `PREDICTION(model USING :query AS DATA1, line AS DATA2)` scores each one.

## Privileges

`CREATE SESSION`, `CREATE TABLE`, `CREATE MINING MODEL`, `EXECUTE` on `DBMS_VECTOR`, and a tablespace quota. `up` also grants `CREATE VIEW`, `CREATE PROCEDURE`, `CREATE SEQUENCE`, `CREATE TRIGGER`, `CREATE PROPERTY GRAPH`, and `CREATE JOB` to its own user, which Oracle Agent Memory needs.

## Limits

- Token counts are [estimates](TOKENS.md), typically about 10% off for the models that were measured.
- The ranker reads English best, and only the first 300 characters of a line.
- Source code is the hardest case: an agent that needs exact code reads it again, which costs a step.
- A test report with many failures can exceed its budget. The omitted lines are marked and can be read back.
