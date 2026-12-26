"""Does the plugin lower the bill? The same bug-fixing tasks with and without it, on pi.

    uv venv /tmp/bench-venv && uv pip install --python /tmp/bench-venv pytest
    PATH=/tmp/bench-venv/bin:$PATH python3 benchmark/run.py run --runs 12 --out /tmp/bench-out
    python3 benchmark/run.py report --out benchmark/results   # or /tmp/bench-out, for your own runs

Every run gets a new directory, so no fix is remembered from another run. Point
ORACLE_VECTOR_AGENT_HOME at a database of its own: runs are stored like any other session.
Costs are the ones pi reports. pi runs without your settings, extensions and skills.
Time spent waiting for a provider that refuses requests is left out, and a run that
the provider ends is done again; `redone` in the report counts those.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent.resolve()
PLUGIN = HERE.parent / "plugin/pi/extension.ts"
MODEL = "opencode-go/deepseek-v4.1-flash"
TOLD = (
    "Run ./run-tests without piping or filtering its output, because the failure details matter. Fix all failing tests in "
    "invoice_app without changing the tests, then rerun ./run-tests until all tests pass. Report the fixes and final test summary."
)
ASKED = (
    "The test suite of this project fails. Run it with '{run}', find the bugs in {package}/ and fix them. "
    "Do not change the tests. You are done when the whole suite passes."
)
REPORT = ASKED.format(run="./run-tests", package="invoice_app")
FILES = ASKED.format(run="python -m pytest", package="billing")
# name: (project, pytest -v, prompt)
CONDITIONS = {
    "report-v-told": ("report", True, TOLD),  # the published task of version 0.3
    "report-v": ("report", True, REPORT),
    "report-plain": ("report", False, REPORT),
    "files-v": ("files", True, FILES),  # the published task of version 0.4
    "files-plain": ("files", False, FILES),
}
METRICS = ("cost", "uncached", "cached", "output", "requests", "tools", "chars", "seconds")


def project(kind: str, verbose: bool, where: Path) -> None:
    if kind == "report":
        shutil.copytree(HERE / "report", where)
        settings = where / "run-tests"
    else:
        subprocess.run([sys.executable, HERE / "files.py", where], check=True)
        settings = where / "pytest.ini"
    if not verbose:
        settings.write_text(settings.read_text().replace(" -v --tb", " --tb").replace("addopts = -v\n", ""))
    (where / ".gitignore").write_text("__pycache__\n.pytest_cache\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "start"]):
        subprocess.run([*git, *command], cwd=where, check=True)


def clean_pi(out: Path) -> dict[str, str]:
    """An agent directory with your login and nothing else of yours."""
    mine = Path(os.environ.get("PI_CODING_AGENT_DIR", Path.home() / ".pi/agent"))
    clean = out / "pi"
    clean.mkdir(exist_ok=True)
    for name in ("auth.json", "models-store.json"):
        if (mine / name).exists() and not (clean / name).exists():
            (clean / name).symlink_to(mine / name)
    (clean / "settings.json").write_text(json.dumps({"retry": {"maxRetries": 90, "baseDelayMs": 2000, "maxAgentDelayMs": 8000}}))
    return {**os.environ, "PI_CODING_AGENT_DIR": str(clean)}


def drive(command: list[str], where: Path, env: dict[str, str], log: Path) -> tuple[list[dict], float, bool]:
    """Run pi; return its messages, the seconds it worked, and whether the provider ended the run."""
    messages, waited, refused_at, turn_at = [], 0.0, None, 0.0
    started = time.time()
    with log.open("w") as copy, log.with_suffix(".err").open("w") as errors:
        pi = subprocess.Popen(command, cwd=where, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True)
        for line in pi.stdout:
            now = time.time()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind in ("message_update", "tool_execution_update"):
                continue
            copy.write(line)
            if kind == "turn_start":
                turn_at = now
            elif kind == "message_end":
                message = event["message"]
                messages.append(message)
                if message["role"] == "assistant":
                    if message.get("stopReason") == "error":
                        refused_at = refused_at or turn_at
                    elif refused_at:
                        waited += turn_at - refused_at
                        refused_at = None
        pi.wait()
        gave_up = refused_at is not None or pi.returncode != 0
    return messages, time.time() - started - waited, gave_up


def once(condition: str, arm: str, number: int, out: Path) -> dict:
    kind, verbose, prompt = CONDITIONS[condition]
    where = out / "work" / uuid.uuid4().hex[:12] / "project"  # says nothing about the arm
    where.parent.mkdir(parents=True)
    project(kind, verbose, where)
    command = ["pi", "--no-extensions", "--no-session", "--model", MODEL, "-p", "--mode", "json"]
    if arm == "with":
        command += ["-e", str(PLUGIN)]
    log = out / "logs" / f"{condition}.{arm}.{number}.{where.parent.name}.jsonl"
    log.parent.mkdir(exist_ok=True)
    messages, seconds, gave_up = drive([*command, prompt], where, clean_pi(out), log)
    if gave_up:
        with (out / "redone.jsonl").open("a") as redone:
            redone.write(json.dumps({"condition": condition, "arm": arm, "run": number}) + "\n")
        print(condition, arm, number, "ended by the provider, again in a minute", flush=True)
        time.sleep(60)
        return once(condition, arm, number, out)
    row = {"condition": condition, "arm": arm, "run": number} | dict.fromkeys((*METRICS, "shortened"), 0) | {"seconds": seconds}
    for message in messages:
        if message.get("stopReason") == "error":
            continue
        if message["role"] == "assistant":
            use = message.get("usage") or {}
            row["requests"] += 1
            row["uncached"] += use.get("input", 0) + use.get("cacheWrite", 0)
            row["cached"] += use.get("cacheRead", 0)
            row["output"] += use.get("output", 0)
            row["cost"] += (use.get("cost") or {}).get("total", 0)
            row["tools"] += sum(part["type"] == "toolCall" for part in message["content"])
        elif message["role"] == "toolResult":
            text = "".join(part.get("text", "") for part in message["content"])
            row["chars"] += len(text)
            row["shortened"] += "Full output: local://" in text
    tests = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=where, capture_output=True, text=True)
    same = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "tests"], cwd=where).returncode == 0
    row["solved"] = tests.returncode == 0 and "463 passed" in tests.stdout and same
    if kind == "report":
        check = subprocess.run([sys.executable, HERE / "report_check.py", where], cwd=where, capture_output=True)
        row["solved"] &= check.returncode == 0
    with (out / "rows.jsonl").open("a") as rows:
        rows.write(json.dumps(row) + "\n")
    print(condition, arm, number, "solved" if row["solved"] else "NOT SOLVED", f"${row['cost']:.4f} {row['seconds']:.0f}s", flush=True)
    return row


def pair(condition: str, number: int, out: Path) -> None:
    """One run of each arm, one after the other; the arms take turns to go first."""
    for arm in ("without", "with") if number % 2 == 0 else ("with", "without"):
        once(condition, arm, number, out)


def report(out: Path) -> dict:
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    pick = random.Random(1)
    result: dict = {}
    for condition in CONDITIONS:
        arms = {arm: [r for r in rows if r["condition"] == condition and r["arm"] == arm] for arm in ("without", "with")}
        if not all(arms.values()):
            continue
        lost = [json.loads(line) for line in (out / "redone.jsonl").read_text().splitlines()] if (out / "redone.jsonl").exists() else []
        entry: dict = {arm: {"redone": sum(r["condition"] == condition and r["arm"] == arm for r in lost), "runs": len(found), "solved": sum(r["solved"] for r in found), "shortened": statistics.median(r["shortened"] for r in found)} for arm, found in arms.items()}
        for metric in METRICS:
            values = {arm: [r[metric] for r in found] for arm, found in arms.items()}
            middle = {arm: statistics.median(v) for arm, v in values.items()}
            changes = sorted(
                statistics.median(pick.choices(values["with"], k=len(values["with"])))
                / statistics.median(pick.choices(values["without"], k=len(values["without"]))) - 1
                for _ in range(10_000)
            )
            entry[metric] = {
                **{arm: {"median": round(middle[arm], 6), "range": [round(min(v), 6), round(max(v), 6)]} for arm, v in values.items()},
                "change": round(middle["with"] / middle["without"] - 1, 3),
                "interval95": [round(changes[250], 3), round(changes[9749], 3)],
            }
        result[condition] = entry
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("run", "report"))
    parser.add_argument("--runs", type=int, default=12)
    parser.add_argument("--only", choices=CONDITIONS, action="append")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    if options.what == "report":
        print(json.dumps(report(options.out), indent=1))
    else:
        if "ORACLE_VECTOR_AGENT_HOME" not in os.environ:
            sys.exit("Set ORACLE_VECTOR_AGENT_HOME to a home of its own, with its own database.")
        options.out.mkdir(parents=True, exist_ok=True)
        chosen = options.only or list(CONDITIONS)
        with ThreadPoolExecutor(2) as pool:
            for finished in [pool.submit(pair, name, number, options.out) for number in range(options.runs) for name in chosen]:
                finished.result()
