"""Run the README's examples of the optional Oracle libraries and save what they did.

    python/.venv/bin/python docs/diagrams/measure_extras.py user/password@host:port/service

It stores a small invented session, so give it a database you can throw away. Writes ``extras.json``.
"""
from __future__ import annotations

import gzip
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from oracle_vector_agent import OracleConfig, VectorAgent
from oracle_vector_agent.compaction import _ledger
from oracle_vector_agent.oracle.langgraph import make_pre_model_hook

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
APP = ROOT / "benchmark/report/invoice_app"
LOG = json.loads((HERE / "example.json").read_text(encoding="utf-8"))["log"]
QUESTION = "Is our HTTPS still valid?"  # shares no word with "certificate renewed"
TARGET = 8_000


def search(dsn: str, *flags: str) -> dict[str, Any]:
    """The three best lines of the log, and how long the command took."""
    log = "\n".join(LOG)
    command = [sys.executable, "-m", "oracle_vector_agent", "spot", "--query", QUESTION, "--top", "3", "--json", "--dsn", dsn, *flags]
    took = []
    for _ in range(3):
        started = time.perf_counter()
        found = json.loads(subprocess.run(command, input=log, capture_output=True, text=True, check=True).stdout)
        took.append(time.perf_counter() - started)
    return {"seconds": round(statistics.median(took), 1), "best": [[row["line"], round(row["score"], 2), row["text"]] for row in found]}


def conversation() -> list[dict[str, Any]]:
    """An invented session. The outputs in it are the ones of the other pictures, and files of this repository."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": "You are a coding agent."}]

    def ask(words: str) -> None:
        messages.append({"role": "user", "content": words})

    def call(name: str, target: str, result: str) -> None:
        number = f"call-{len(messages)}"
        key = "command" if name == "bash" else "path"
        messages.append({"role": "assistant", "content": "", "tool_calls": [{"id": number, "type": "function", "function": {"name": name, "arguments": json.dumps({key: target})}}]})
        messages.append({"role": "tool", "tool_call_id": number, "content": result})

    report = (HERE / "pytest.txt").read_text(encoding="utf-8")
    captures = ROOT / "benchmark/filters/captures"
    capture = lambda name: gzip.decompress((captures / f"{name}.txt.gz").read_bytes()).decode("utf-8")  # noqa: E731
    ask("Find and fix the failing tests")
    call("bash", "pytest -v", report)
    for path in sorted(APP.rglob("*.py")):
        call("read", f"invoice_app/{path.name}", path.read_text(encoding="utf-8"))
    call("edit", "invoice_app/dates.py", "Edited invoice_app/dates.py: 1 line changed")
    call("bash", "pytest -v", report)
    ask("Why does the image not build?")
    call("bash", "docker build -t app .", capture("docker_build_fail"))
    call("read", "Dockerfile", "FROM python:3.12-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\nRUN python -c \"import nosuchmodule\"\nCOPY . .\nCMD [\"python\",\"app.py\"]")
    call("bash", "git log -30", capture("git_log"))
    call("bash", "npm install", capture("npm_install"))
    ask("Did the nightly backup finish?")
    call("bash", "cat app.log", "\n".join(LOG))
    ask("Back to the image: change the step that broke")
    return messages


def main() -> None:
    config = OracleConfig.from_dsn(sys.argv[1])
    out: dict[str, Any] = {"question": QUESTION, "lines": len(LOG)}
    out |= {"words": search(sys.argv[1]), "meaning": search(sys.argv[1], "--vector")}
    agent = VectorAgent(config, session_id="readme-monday", enable_vector=False)
    messages = conversation()
    for i, message in enumerate(messages):  # what the memory library gets to see during a session
        if message["role"] == "tool":
            agent.shape({"tool": "bash", "command": "x", "text": message["content"]}, messages=messages[: i - 1])
    short, plan = agent.compact(messages, target_tokens=TARGET)
    quiet = VectorAgent(config, session_id="readme-hook", enable_vector=False, enable_memory=False)
    assert make_pre_model_hook(quiet, target_tokens=TARGET)({"messages": messages})["llm_input_messages"] == short
    quiet.close()
    fate = {i: name for name in ("keep", "compact", "drop") for i in getattr(plan, name)}
    steps = [[step.role, "; ".join(f"{c.name} {next(iter(c.arguments.values()), '')}" for t in step.turns for c in t.calls) or step.text, step.tokens, fate[i]] for i, step in enumerate(plan.steps)]
    out["conversation"] = {**plan.summary(), "steps": steps, "ledger": _ledger(plan).split("\n")}
    agent.close()

    later = VectorAgent(config, session_id="readme-the-next-day", enable_vector=False)
    out["recall"] = {"question": "the image that does not build", "found": [item["content"] for item in later.recall("the image that does not build")]}
    later.close()
    (HERE / "extras.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
