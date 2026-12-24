# Engine and database

How the Python package shapes a tool result, and what it keeps in Oracle AI Database 26ai. For the coding agent side, see [`HARNESS-PLUGINS.md`](HARNESS-PLUGINS.md).

## Shaping a result

`shaping/shape.py` takes one tool result and the current request, and returns either the original text or a shorter version.

1. **Decide whether to act.** These pass through unchanged:
   - results under 800 characters, or under 20 lines and 4,000 characters;
   - file reads up to 6,000 characters and 160 lines, because edits need exact text (`.log`, `.out`, and `.err` files are not edited, so they do not count);
   - line ranges the model asked for itself, up to 20,000 characters;
   - unclassified text under 2,400 characters;
   - anything that would shrink by less than 8%.
2. **Classify it** (`classification.py`). Rules only, no model call: test report, structured data, source, documentation, search output, diff, log, or plain text. A shell command counts as a file read only when the program that prints is a reader such as `cat` or `sed`, so `python app.py | tail` is program output.
3. **Score the lines.** `signals.py` finds failures, warnings, and words from the request. The 60 best lines then go to the cross-encoder in the database. `scorer.py` can blend both scores in log-odds space; at the default `alpha` of 1.0 the ranker decides alone, and the signals choose what it sees and step in when it is unavailable.
4. **Select** (`selection.py`). Required lines first (failures, summaries, exit status), then the best remaining lines with a little context, up to a character budget that grows with the input.

   | Family | Always kept | Budget in characters |
   | --- | --- | --- |
   | Test report | failures, summary, exit status | 1,100 + 450 per failure, at most 9,000 |
   | Structured data | fields outside the rows, failing rows | one line per shown row |
   | Source | every declaration that fits, bodies the request names | 1,500 to 6,000 |
   | Documentation | headings, best sections | 1,350 to 5,000 |
   | Log | strongest failures, last lines, exit status | 1,000 to 3,000 |
   | Search | file headers, first lines | 1,250 to 5,000 |
   | Diff | file and hunk headers | 1,300 to 8,000 |
   | Text | first and last lines, strongest failures, exit status | 1,250 to 6,000 |

5. **Store, then render** (`structured.py`, `selection.py`). The original is committed to Oracle first. If that fails, `shape` raises and the caller keeps the original result. Omitted runs become `… [lines 9-80 omitted]`, and the last line is `Full output: local://<id>.log:1-N`. One-line JSON is stored indented, so its parts can be read by line.

## Compacting a conversation

`compaction.py` splits a conversation into steps. A step is one message, or an assistant message together with the results of its tool calls, so a call is never separated from its result.

- System messages and the latest user message always stay.
- The newest steps stay while they fit in 60% of the target, at most eight of them and at least one.
- The others compete on relevance to the request, recency, and importance (failures and edits count more), per token. Each stays whole, becomes one line in a ledger, or is dropped.

`make_pre_model_hook` plugs this into LangGraph. The coding agent adapters do not use it: agents compact their own history.

## Database objects

`up` and `setup` create three tables. [`schema.py`](../python/src/oracle_vector_agent/oracle/schema.py) has the exact definitions.

| Table | Holds |
| --- | --- |
| `VECTOR_AGENT_ARTIFACTS` | original tool output as a `CLOB`, behind `local://` references |
| `VECTOR_AGENT_EVENTS` | tokens before and after, tool, command, and steps of each call; lines the model read back |
| `VECTOR_AGENT_COMPACTIONS` | token counts and a summary of each compaction |

Nothing is deleted automatically. `oracle-vector-agent prune --days 30` deletes older output and the commands that produced it. Token counts stay, so `oracle-vector-agent stats` keeps its totals.

Optional parts create their own tables the first time you use them: `OracleVS` (`VECTOR_AGENT_ITEMS`), Oracle Agent Memory, and the LangGraph checkpointer and store.

## Models

Loaded with [`onnx2oracle`](https://github.com/jasperan/onnx2oracle), which needs a WordPiece tokenizer.

| Name in Oracle | Source | Task | Size | License |
| --- | --- | --- | ---: | --- |
| `MS_MARCO_MINILM_L_12_V2` | `cross-encoder/ms-marco-MiniLM-L-12-v2` | ranking (default) | 134.3 MB | Apache-2.0 |
| `ALL_MINILM_L6_V2` | `sentence-transformers/all-MiniLM-L6-v2` | embeddings, 384 dimensions | 90.7 MB | Apache-2.0 |
| `MS_MARCO_ELECTRA_BASE` | `cross-encoder/ms-marco-electra-base` | ranking (optional) | 438.8 MB | Apache-2.0 |

Ranking is one SQL statement per result: the candidate lines travel as a JSON array, `JSON_TABLE` unpacks them, and `PREDICTION(model USING :query AS DATA1, line AS DATA2)` scores each one.

## Privileges

`CREATE SESSION`, `CREATE TABLE`, `CREATE MINING MODEL`, `EXECUTE` on `DBMS_VECTOR`, and a tablespace quota. `up` also grants `CREATE VIEW`, `CREATE PROCEDURE`, `CREATE SEQUENCE`, `CREATE TRIGGER`, `CREATE PROPERTY GRAPH`, and `CREATE JOB` to its own user, which Oracle Agent Memory needs.

## Limits

- Token counts are estimates, good for comparing before and after.
- The ranker reads English best, and only the beginning of very long lines.
- A test report with many failures can exceed its budget. The omitted lines are marked and can be read back.
