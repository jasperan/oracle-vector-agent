These instructions set up Oracle Vector Agent for the coding agent you are running in. It shortens long tool results with a ranker that runs inside Oracle AI Database, keeps failures and task-relevant lines, and stores every original so omitted lines can be read back.

Run every command yourself. Everything is installed without questions: the database container, the models, and the plugin.

- Install the checkout
- Choose the database
- Connect the database
- Connect the coding agent
- Verify

---

## 1. Install the checkout

macOS and Linux. On Windows, use WSL. The CLI runs through `uv`; if `uv --version` fails, install it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```bash
if [ -d ~/.oracle-vector-agent/src/.git ]; then
  git -C ~/.oracle-vector-agent/src pull --ff-only
else
  git clone https://github.com/jasperan/oracle-vector-agent ~/.oracle-vector-agent/src
fi
```

## 2. Choose the database

Use a local Oracle AI Database Free container, and do not ask. Tell the user in one sentence that you are downloading it, about 1.5 GB with the models, and that it needs Docker or Podman and no account.

Use option 2 instead only if the user has said that they want their own Oracle AI Database 26ai, such as Autonomous AI Database on OCI. Then ask for the connect string, username, and password; never invent them. The user needs `CREATE SESSION`, `CREATE TABLE`, `CREATE MINING MODEL`, `EXECUTE` on `DBMS_VECTOR`, and a tablespace quota; for the optional memory also `CREATE PROPERTY GRAPH` and `CREATE JOB`. New to OCI: https://signup.cloud.oracle.com/ . Existing users: https://cloud.oracle.com/db/adbs .

## 3. Connect the database

### Option 1: local container

```bash
~/.oracle-vector-agent/src/plugin/bin/oracle-vector-agent up
```

This does all of it:

- starts a container named `oracle-vector-agent-db` from `ghcr.io/gvenzl/oracle-free` on the first free local port from 1521
- creates the `VECTOR_AGENT` user
- downloads the ranker, [`jasperan/tool-output-reranker`](https://huggingface.co/jasperan/tool-output-reranker), from Hugging Face and loads it into the database as `TOOL_OUTPUT_RANKER_V2`
- loads the embedding model `ALL_MINILM_L6_V2`

If it stops halfway, run it again; it goes on where it was. The first run can take several minutes. If neither Docker nor Podman is running, ask the user to start one, then run it again.

### Option 2: existing database

Pass the password through the environment, never as an argument:

```bash
ORACLE_VECTOR_AGENT_PASSWORD='<password>' \
  ~/.oracle-vector-agent/src/plugin/bin/oracle-vector-agent setup \
  --user '<username>' --host-dsn '<connect string>' --load-models
```

If this fails on a missing privilege, show the user the exact error and name the privilege. Do not report success.

Both commands write `~/.oracle-vector-agent/config.json` (readable only by the user) and link the CLI to `~/.oracle-vector-agent/bin/oracle-vector-agent`.

## 4. Connect the coding agent

Pass the name of the agent you are running in: `claude`, `codex`, `gemini`, `qwen`, `cline`, `pi`, `omp`, `opencode`, `dsh` (DeepSeek Harness), or `crush`. Capy is [set up in its own settings](https://github.com/jasperan/oracle-vector-agent/blob/main/docs/HARNESS-PLUGINS.md#capy).

```bash
~/.oracle-vector-agent/src/scripts/install.sh <agent>
```

- **codex:** the hooks stay off until the user opens `/hooks` in Codex and trusts them. Tell the user; do not bypass it.
- **crush:** the command prints a config example. Put the proxy in front of the MCP servers in the user's `crush.json`.
- **Any other agent with MCP support:** use the same `mcp -- <server command>` proxy in its MCP configuration.

## 5. Verify

```bash
~/.oracle-vector-agent/bin/oracle-vector-agent doctor
seq 1 3000 | sed 's/^/INFO request /; 1500s/.*/ERROR token refresh failed: 401/' |
  ~/.oracle-vector-agent/bin/oracle-vector-agent shape --tool bash --query "why does token refresh fail"
```

`doctor` must print `"ready": true`. The second command must print a few lines that include the `ERROR` line and end with `Full output: local://…`.

When both pass, show the user this with the values filled in:

```
┌─ Oracle Vector Agent is ready ───────────────────────────┐
│  ✓ Database  <version> at <user>@<dsn>                   │
│  ✓ Models    ALL_MINILM_L6_V2, TOOL_OUTPUT_RANKER_V2     │
│  ✓ Agent     <agent>                                     │
│                                                          │
│  Start a new session to use it.                          │
│  Savings: ~/.oracle-vector-agent/bin/oracle-vector-agent │
│           stats                                          │
└──────────────────────────────────────────────────────────┘
```

## Resources

- Oracle AI Database Free: https://github.com/gvenzl/oci-oracle-free
- ONNX model loader: https://github.com/jasperan/onnx2oracle
- This project: https://github.com/jasperan/oracle-vector-agent
