"""omp as a Harbor agent, with or without Oracle Vector Agent.

Both arms get the same omp binary, model, settings and prompt. The only
difference is the extension that `plugin=true` loads.

The task containers never see a real login: omp talks to an `omp auth-gateway`
on the host, with a token that is only good for the model under test.
"""

import json
import os
import shlex
import tempfile
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

OMP = "/opt/omp/omp"
PLUGIN = "/opt/ova/plugin/omp/extension.ts"
# The worker is started as `$ORACLE_VECTOR_AGENT_PYTHON -m oracle_vector_agent worker …`.
WORKER = "/opt/ova-bench/worker"
SESSIONS = "/logs/agent/sessions"


def usage(directory: Path) -> dict:
    """Add up what every model request in the saved sessions used, subagents too."""
    total = dict(requests=0, input=0, output=0, cache_read=0, cache_write=0, cost=0.0, limited=0)
    seen = set()
    for file in sorted(directory.rglob("*.jsonl")):
        for line in file.read_text(errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # The last line, when the time limit cut it.
            message = entry.get("message") or {}
            if entry.get("type") != "message" or message.get("role") != "assistant" or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            if message.get("stopReason") == "error" and any(
                word in str(message.get("errorMessage", "")).lower() for word in ("429", "rate limit", "usage limit", "credentials_exhausted")
            ):
                total["limited"] += 1
            used = message.get("usage") or {}
            total["requests"] += 1
            total["input"] += used.get("input", 0)
            total["output"] += used.get("output", 0)
            total["cache_read"] += used.get("cacheRead", 0)
            total["cache_write"] += used.get("cacheWrite", 0)
            total["cost"] += (used.get("cost") or {}).get("total", 0)
    return total


class Omp(BaseAgent):
    def __init__(self, *args, plugin: bool = False, thinking: str = "medium", **kwargs):
        super().__init__(*args, **kwargs)
        self.plugin = str(plugin).lower() == "true"
        self.thinking = thinking

    @staticmethod
    def name() -> str:
        return "omp"

    def version(self) -> str:
        return os.environ["OMP_VERSION"]

    async def setup(self, environment: BaseEnvironment) -> None:
        home = (await environment.exec("echo $HOME")).stdout.strip()
        model = self.model_name
        files = {
            f"{home}/.omp/agent/models.yml": json.dumps(
                {
                    "providers": {
                        "anthropic": {
                            "baseUrl": os.environ["TBENCH_GATEWAY"],
                            "transport": "pi-native",
                            "apiKey": Path(os.environ["TBENCH_TOKEN_FILE"]).read_text().strip(),
                        }
                    }
                }
            ),
            f"{home}/.omp/agent/config.yml": json.dumps(
                {
                    "modelRoles": dict.fromkeys(("default", "smol", "slow", "task", "commit"), model),
                    "update": {"auto": False},
                }
            ),
        }
        if self.plugin:
            files[f"{home}/.oracle-vector-agent/config.json"] = Path(os.environ["TBENCH_CONFIG_FILE"]).read_text()
            files["/opt/ova-bench/isolated.py"] = (Path(__file__).parent / "isolated.py").read_text()
            files[WORKER] = '#!/bin/sh\nshift 2\nexec /opt/ova/python/.venv/bin/python /opt/ova-bench/isolated.py "$@"\n'
        for target, text in files.items():
            with tempfile.NamedTemporaryFile("w", suffix=".json") as local:
                local.write(text)
                local.flush()
                await environment.exec(f"mkdir -p {shlex.quote(str(Path(target).parent))}")
                await environment.upload_file(local.name, target)
        checks = [f"{OMP} --version"]
        if self.plugin:
            checks.append(f"chmod -R a+rX {Path(WORKER).parent} && chmod a+x {WORKER}")
            # Fails the trial, instead of quietly measuring omp without the plugin.
            checks.append(f"{WORKER} -m oracle_vector_agent doctor")
        result = await environment.exec(" && ".join(checks), timeout_sec=120)
        if result.return_code:
            raise RuntimeError(f"setup failed: {result.stdout} {result.stderr}")

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        command = [OMP, "-p", "--model", self.model_name, "--thinking", self.thinking]
        command += ["--approval-mode", "yolo", "--allow-home", "--no-title", "--wait-async", "--session-dir", SESSIONS]
        if self.plugin:
            command += ["-e", PLUGIN]
        command += ["--", instruction]
        try:
            await environment.exec(
                f"umask 000; {shlex.join(command)} </dev/null >/logs/agent/omp.txt 2>&1",
                env={"ORACLE_VECTOR_AGENT_PYTHON": WORKER} if self.plugin else None,
            )
        finally:
            # omp keeps its sessions private to the container's user.
            await environment.exec("chmod -R a+rX /logs/agent", user="root")
            used = usage(self.logs_dir / "sessions")
            context.n_input_tokens = used["input"] + used["cache_read"] + used["cache_write"]
            context.n_cache_tokens = used["cache_read"]
            context.n_output_tokens = used["output"]
            context.cost_usd = used["cost"]
            context.metadata = used
