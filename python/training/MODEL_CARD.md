---
license: apache-2.0
language:
- en
base_model: cross-encoder/ms-marco-MiniLM-L6-v2
datasets:
- KRLabsOrg/tool-output-extraction-swebench
pipeline_tag: text-ranking
library_name: sentence-transformers
tags:
- cross-encoder
- reranker
- tool-output
- coding-agents
- context-pruning
- oracle-ai-database
---

# Tool Output Reranker

Coding agents read a lot of output they do not need: passing tests, log noise, whole files. This small cross-encoder scores each line of a tool result against what the agent is trying to find out, so the lines that matter can stay and the rest can go.

It is [`ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2), fine-tuned on [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench), an excellent open dataset of real tool output by Ádám Kovács and KR Labs. It has 22.7 million parameters, is a 91 MB download, and is made to run inside Oracle AI Database, as the ranker of Oracle Vector Agent.

## Results

Held-out test split of [Squeez](https://huggingface.co/datasets/KRLabsOrg/tool-output-extraction-swebench), run through the whole Oracle Vector Agent engine. It shortened about 460 of the 618 results; the others are too small to cut. "Lines kept" is the share of the marked lines that survive, averaged over results.

Ranked inside Oracle AI Database 26ai:

| Model | Lines kept | At least one kept | Size after | Median time |
| --- | ---: | ---: | ---: | ---: |
| ms-marco-MiniLM-L12-v2 | 53.8% | 78.8% | 20.4% | 1,619 ms |
| **this model** | **62.4%** | **85.8%** | 21.0% | **767 ms** |

Against its own base model, in an earlier run outside the database:

| Model | Lines kept | At least one kept | Size after |
| --- | ---: | ---: | ---: |
| ms-marco-MiniLM-L6-v2 | 53.6% | 79.3% | 20.7% |
| **this model** | **60.0%** | **84.1%** | 21.0% |

The numbers include the engine's own rules, for example that failures always stay, so they do not describe the model alone. Compare rows within one table only. Times are from a busy machine.

## Use it

The document is not a bare line. The model was trained on a line with its neighbors: `line | line before | line after`, cut to 300, 100, and 100 characters. Use the same form.

```python
from sentence_transformers import CrossEncoder

model = CrossEncoder("jasperan/tool-output-reranker")

question = "why does token refresh fail"
lines = [
    "INFO request 88 served in 4 ms",
    "INFO request 89 served in 5 ms",
    "ERROR token refresh failed: 401 unauthorized for user ada",
    "INFO request 91 served in 0 ms",
]

def view(i):
    before = lines[i - 1].strip()[:100] if i else ""
    after = lines[i + 1].strip()[:100] if i + 1 < len(lines) else ""
    return f"{lines[i].strip()[:300]} | {before} | {after}"

scores = model.predict([(question, view(i)) for i in range(len(lines))])
print(lines[scores.argmax()])
# ERROR token refresh failed: 401 unauthorized for user ada
```

Scores are logits: they order the lines of one result, and are not probabilities.

### Inside Oracle AI Database

[`onnx2oracle`](https://github.com/jasperan/onnx2oracle) converts the model, tokenizer included, and loads it:

```bash
onnx2oracle load --from-huggingface jasperan/tool-output-reranker \
  --task reranker --name TOOL_OUTPUT_RANKER --dsn user/password@host:port/service
```

Then ranking is plain SQL, next to the data:

```sql
WITH viewed AS (
  SELECT line, SUBSTR(line, 1, 300) || ' | ' ||
         SUBSTR(LAG(line)  OVER (ORDER BY line_number), 1, 100) || ' | ' ||
         SUBSTR(LEAD(line) OVER (ORDER BY line_number), 1, 100) AS line_view
  FROM   tool_output
)
SELECT line, PREDICTION(TOOL_OUTPUT_RANKER USING :question AS DATA1, line_view AS DATA2) AS score
FROM   viewed
ORDER  BY score DESC
FETCH  FIRST 20 ROWS ONLY;
```

## Training

- **Data:** the train split of Squeez (10,508 examples, Apache-2.0), revision `f7a861808a1bd40acb8c9e9ed858f5d3986568fe`. No private data and no data from users.
- **Examples:** up to 10 marked lines per result, and more unmarked ones, some of them right beside a marked line. The question is the request, the task, or both.
- **Setup:** binary cross-entropy, 3 epochs, batch 64, learning rate 4e-5, AdamW. 19 minutes on one NVIDIA A10. The best epoch was chosen on the dev split.
- **Lengths:** 62 tokens for the question and 192 for the line. Put what matters first in the question.

Oracle Vector Agent can go on from here: `oracle-vector-agent ranker train` takes the latest version of this model and fine-tunes it on lines that the user's own agents missed. That happens on the user's machine, and nothing is uploaded.

## Limits

- English only, and most real examples come from Python projects. The JavaScript, Rust, Go, and Docker examples are synthetic.
- The labels come from a language model, not from people. The dataset's authors reviewed the test split by hand.
- Irrelevant lines get higher scores than from the base model (about -3 instead of -11 in one log). A threshold tuned for the base model lets more of them through.
- It misses more than a third of the marked lines at this size. Keep the original output within reach of the agent.
- Not made for web search or document retrieval.

## Versions

Each release has a tag. Pin one, because `main` can change.

| Tag | What changed |
| --- | --- |
| `v1` | first release |

## Credits

This model exists because of **[Squeez](https://github.com/KRLabsOrg/squeez)** by Ádám Kovács and KR Labs. They ran thousands of tool calls on real repositories, marked the lines that answer a question, reviewed the test split by hand, and published it all under Apache-2.0. They also have their own models for the same task, which are worth a look. If you use this model, please cite their paper:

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
```

The base model is by the [Sentence Transformers](https://www.sbert.net/) team, trained on MS MARCO.
