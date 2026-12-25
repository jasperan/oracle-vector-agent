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
2. **Classify it** (`classification.py`). Rules only, no model call: test report, structured data, source, documentation, search output, diff, log, or plain text. A shell command counts as a file read only when the program that prints is a reader such as `cat` or `sed`, so `python app.py | tail` is program output.
3. **Score the lines.** `signals.py` finds failures, warnings, and words from the question. Up to 40 of the best lines, never two in a row, then go to the cross-encoder in the database, each together with the line before and after it. Neighbors of a ranked line inherit 85% of its score. A line's final score is three quarters ranker and one quarter signals; without a ranker, the signals decide alone.

   The question starts with what the agent is after right now: the description of the call, then the end of its last message, then your request. The ranker reads about 64 tokens of it, so the order matters.
4. **Select** (`selection.py`). Required lines first (failures, summaries, exit status), then the best remaining lines with a little context, up to a character budget that grows with the input.

   | Family | Always kept | Budget in characters |
   | --- | --- | --- |
   | Test report | failures, summary, exit status | 1,100 + 450 per failure, at most 9,000 |
   | Structured data | fields outside the rows, failing rows | one line per shown row |
   | Source | bodies the question names, then the best-ranked passages (up to 60% of the budget), then declarations | 1,500 to 6,000 |
   | Documentation | headings, best sections | 1,350 to 5,000 |
   | Log | strongest failures, last lines, exit status | 1,000 to 3,000 |
   | Search | file headers, first lines | 1,250 to 5,000 |
   | Diff | file and hunk headers | 1,300 to 8,000 |
   | Text | first and last lines, strongest failures, exit status | 1,250 to 6,000 |

5. **Store, then render** (`structured.py`, `selection.py`). The original is committed to Oracle first. If that fails, `shape` raises and the caller keeps the original result. Omitted runs become `… [lines 9-80 omitted: 71 INFO, 1 WARN]`, and the last line is `Full output: local://<id>.log:1-N`. One-line JSON is stored indented, so its parts can be read by line.

## Comparing checks

`shaping/checks.py` reads the results of pytest, unittest, `go test`, `cargo test`, Jest, Vitest, `node --test`, tsc, mypy, ruff, ESLint, rustc, `go build`, and `go vet`. It covers short output too, which is not shaped. When the same check ran before in this checkout, `progress.py` puts a note above the output: which failures are gone, new, or unchanged, and how many files changed in between.

- The note adds to the output. A failure that is still there is always shown again.
- A run of selected tests speaks only for those tests. A run that stopped early (`-x`, `--bail`) never claims that a failure is gone.
- Output that may be incomplete, such as `pytest | grep FAILED`, is not compared.

When a failure goes away, the code change between the two runs is stored as its fix. If the same failure comes back in any session on the same project, the note shows that change. Changes to more than 12 files are not stored, because they do not say what fixed anything. Values that look like passwords, tokens, or keys are replaced with `[redacted]`, which can miss some.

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
| `VECTOR_AGENT_EVENTS` | tokens before and after, tool, command, project, question, shown lines, and ranker of each call; lines the model read back |
| `VECTOR_AGENT_RUNS` | failures of the last run of each check, per checkout |
| `VECTOR_AGENT_FIXES` | code changes that made a failure go away, per project |
| `VECTOR_AGENT_COMPACTIONS` | token counts and a summary of each compaction |

Nothing is deleted automatically. `oracle-vector-agent prune --days 30` deletes older output, commands, questions, check runs, fixes, and snapshots. Token counts stay, so `oracle-vector-agent stats` keeps its totals.

Optional parts create their own tables the first time you use them: `OracleVS` (`VECTOR_AGENT_ITEMS`), Oracle Agent Memory, and the LangGraph checkpointer and store.

## Models

Loaded with [`onnx2oracle`](https://github.com/jasperan/onnx2oracle), which needs a WordPiece tokenizer.

| Name in Oracle | Source | Task | Size | License |
| --- | --- | --- | ---: | --- |
| `MS_MARCO_MINILM_L_6_V2` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | ranking (default) | 91 MB | Apache-2.0 |
| `MS_MARCO_MINILM_L_12_V2` | `cross-encoder/ms-marco-MiniLM-L-12-v2` | ranking (optional; default before 0.4) | 134.3 MB | Apache-2.0 |
| `ALL_MINILM_L6_V2` | `sentence-transformers/all-MiniLM-L6-v2` | embeddings, 384 dimensions | 90.7 MB | Apache-2.0 |
| `MS_MARCO_ELECTRA_BASE` | `cross-encoder/ms-marco-electra-base` | ranking (optional) | 438.8 MB | Apache-2.0 |

### Which ranker keeps the right lines

Measured on the 464 examples of the [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench) test split ([paper](https://arxiv.org/abs/2604.04979)) that the engine shortens. Each has tool output from a coding task and the lines that answer a question marked.

| Engine and ranker | Marked lines kept | At least one kept | Size after | Ranking time |
| --- | ---: | ---: | ---: | ---: |
| 0.3, `MS_MARCO_MINILM_L_12_V2` | 48.5% | 73.4% | 19.4% | 1,477 ms |
| 0.4, `MS_MARCO_MINILM_L_12_V2` | 52.1% | 78.2% | 20.4% | 1,360 ms |
| 0.4, `MS_MARCO_MINILM_L_6_V2` (default) | 53.6% | 79.3% | 20.7% | 894 ms |
| 0.4, fine-tuned (below) | **60.0%** | **84.1%** | 21.0% | **883 ms** |

Quality was computed outside the database with the same weights. Ranking time is the median of 12 long results in the database, on a busy machine. Whole-file source reads now need the ranker too, which 0.3 did not use for them; that adds about a second on long files.

### Train your own

Two sources of examples: the public dataset above, and your own sessions. Every time an agent reads omitted lines back, that shows a wrong cut, and `ranker export` writes those cuts out.

```bash
cd python
oracle-vector-agent ranker export --out read-backs.jsonl
uv run --with 'torch==2.6.0' --with 'transformers<5' training/train_ranker.py \
  --out ~/ova-ranker --read-backs read-backs.jsonl
```

The script prints the commands that load the model into Oracle and compare it. `ranker compare --use-if-better` runs both models on held-out examples inside the database, and switches only when the new one keeps more of the right lines and results grow by at most 5%. `ranker use <model>` switches back.

Training took 19 minutes on one NVIDIA A10. The weights are not part of this repository.

### How ranking runs

Ranking is one SQL statement per result: the candidate lines travel as a JSON array, `JSON_TABLE` unpacks them, and `PREDICTION(model USING :query AS DATA1, line AS DATA2)` scores each one.

## Privileges

`CREATE SESSION`, `CREATE TABLE`, `CREATE MINING MODEL`, `EXECUTE` on `DBMS_VECTOR`, and a tablespace quota. `up` also grants `CREATE VIEW`, `CREATE PROCEDURE`, `CREATE SEQUENCE`, `CREATE TRIGGER`, `CREATE PROPERTY GRAPH`, and `CREATE JOB` to its own user, which Oracle Agent Memory needs.

## Limits

- Token counts are estimates, good for comparing before and after.
- The ranker reads English best, and only the first 300 characters of a line.
- Source code is the hardest case: an agent that needs exact code reads it again, which costs a step.
- A test report with many failures can exceed its budget. The omitted lines are marked and can be read back.
