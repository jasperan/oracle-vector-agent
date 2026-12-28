# oracle-vector-agent

The Python engine behind [Oracle Vector Agent](../README.md): it shortens tool results, ranks lines with an ONNX model inside Oracle AI Database, and compacts conversations.

## Set up

```bash
uv sync --extra dev
../plugin/bin/oracle-vector-agent up      # or: setup --user … --host-dsn … --load-models
```

## Use

```python
from oracle_vector_agent import OracleConfig, VectorAgent

agent = VectorAgent(OracleConfig.from_env(), session_id="my-session")

result = agent.shape(
    {"tool": "bash", "command": "pytest tests/", "text": raw_output},
    messages=conversation,            # OpenAI, Anthropic, or LangChain messages
)
result.text                           # what the model should see
result.artifact_ref                   # "local://000101.log:1-86", or None if unchanged

agent.observe({"tool": "bash", "command": "pytest tests/", "text": raw_output, "cwd": "/my/project"})
                                      # "" or a note: what changed since the last run, known fixes
agent.read_artifact("local://000101.log:9-80")["text"]
agent.rank_items(lines, query="fix the failing token refresh test")
compacted, plan = agent.compact(conversation, target_tokens=64_000)
agent.recall("why does token refresh fail")
agent.stats()                         # this session; agent.store.stats() for all of them
agent.close()
```

Three optional arguments make the savings more exact: `shape(..., input_price=3.0)` records your model's price in USD per million input tokens, `shape(..., model="claude-opus-5")` sets [how many characters make a token](../docs/TOKENS.md), and `read_artifact(..., for_model=True)` subtracts what the model reads back.

Two more fields help the ranker: `purpose` in the first argument says what this call is for, and the last assistant message in `messages` says what the agent is after. `observe` needs a Git repository and the complete output.

`shape` raises when the original cannot be stored. Keep the original result in that case, or let `ShapedTool` do it:

```python
from oracle_vector_agent import ShapedTool

@ShapedTool(agent, tool="bash")
def run(command: str) -> str: ...
```

`enable_vector=False` and `enable_memory=False` skip `OracleVS` and Oracle Agent Memory, which start more slowly. The coding agent plugins use them only with `ORACLE_VECTOR_AGENT_FULL_STACK=1`.

### LangGraph

```python
from oracle_vector_agent.oracle.langgraph import make_pre_model_hook

create_react_agent(model, tools, pre_model_hook=make_pre_model_hook(agent, target_tokens=64_000))
```

The graph keeps the full history; only the model's input shrinks. `VectorAgentGraph` in the same module is a small graph with Oracle checkpoints.

## Test

```bash
.venv/bin/python -m pytest -q
ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN='user/password@host:port/service' .venv/bin/python -m pytest -q
.venv/bin/python -m oracle_vector_agent bench
```

`bench --tune` also searches the ranker's calibration.

`training/train_ranker.py` fine-tunes the ranking model; see [Train on your own misses](../docs/PLUGIN-ORACLE.md#train-on-your-own-misses).
