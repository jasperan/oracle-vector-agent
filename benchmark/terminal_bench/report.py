"""Turn a Harbor job into one row per run, and compare the two arms.

    python benchmark/terminal_bench/report.py collect JOB_DIR rows.jsonl
    python benchmark/terminal_bench/report.py show rows.jsonl
    python benchmark/terminal_bench/report.py summary rows.jsonl summary.json

Every task counts the same: its passes are averaged first. The ranges are 95%
intervals from drawing whole tasks again, 10,000 times.
"""

import json
import random
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path


def collect(job: Path, out: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from omp_agent import usage

    rows = []
    for file in sorted(job.glob("*/result.json")):
        trial = json.loads(file.read_text())
        ran = trial.get("agent_execution") or {}
        seconds = None
        if ran.get("started_at") and ran.get("finished_at"):
            start, end = (datetime.fromisoformat(ran[key].replace("Z", "+00:00")) for key in ("started_at", "finished_at"))
            seconds = round((end - start).total_seconds(), 1)
        rewards = (trial.get("verifier_result") or {}).get("rewards") or {}
        rows.append(
            {
                "task": trial["task_name"].rsplit("/", 1)[-1],
                "plugin": trial["config"]["agent"]["kwargs"]["plugin"],
                "solved": rewards.get("reward", 0) == 1,
                "seconds": seconds,
                "error": (trial.get("exception_info") or {}).get("exception_type"),
                **usage(file.parent / "agent" / "sessions"),
            }
        )
    rows.sort(key=lambda row: (row["task"], row["plugin"]))
    out.write_text("".join(json.dumps(row) + "\n" for row in rows))
    print(f"{len(rows)} runs")


MEASURES = ("new_input", "cached_input", "all_input", "output", "all_tokens", "cost", "seconds", "requests")


def read(file: Path) -> list[dict]:
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    for row in rows:
        row["new_input"] = row["input"] + row["cache_write"]
        row["cached_input"] = row["cache_read"]
        row["all_input"] = row["new_input"] + row["cached_input"]
        row["all_tokens"] = row["all_input"] + row["output"]
    return rows


def compare(rows: list[dict]) -> dict:
    """Totals and averages of each arm; the changes are of the averages, in percent or points."""
    tasks = defaultdict(lambda: ([], []))
    for row in rows:
        tasks[row["task"]][row["plugin"]].append(row)
    both = [arms for arms in tasks.values() if arms[0] and arms[1]]
    average = lambda pairs, arm: sum(pair[arm] for pair in pairs) / len(pairs)

    def measure(name: str, change) -> dict:
        pairs = [tuple(sum(row[name] or 0 for row in arm) / len(arm) for arm in arms) for arms in both]
        rng = random.Random(0)
        drawn = sorted(change(rng.choices(pairs, k=len(pairs))) for _ in range(10_000))
        return {
            "total": [round(sum(row[name] or 0 for arms in both for row in arms[arm]), 4) for arm in (0, 1)],
            "average": [average(pairs, arm) for arm in (0, 1)],
            "change": round(change(pairs), 1),
            "interval": [round(drawn[250], 1), round(drawn[9750], 1)],
        }

    points = lambda pairs: 100 * (average(pairs, 1) - average(pairs, 0))
    percent = lambda pairs: 100 * (average(pairs, 1) / average(pairs, 0) - 1)
    return {
        "tasks": len(both),
        "runs": [sum(len(arms[arm]) for arms in both) for arm in (0, 1)],
        "solved": measure("solved", points),
        **{name: measure(name, percent) for name in MEASURES},
    }


def show(rows: list[dict]) -> None:
    result = compare(rows)
    print(f"{len(rows)} runs, {result['tasks']} tasks with runs of both kinds")
    print(f"{'':12} {'total':>26} {'average':>23}  change")
    for name in ("solved", *MEASURES):
        found, unit = result[name], " points" if name == "solved" else "%"
        total = " ".join(f"{value:12,.{2 if name == 'cost' else 0}f}" for value in found["total"])
        average = " ".join(f"{value:11,.4g}" for value in found["average"])
        print(f"{name:12} {total:>26} {average:>23} {found['change']:+6.1f}{unit} ({found['interval'][0]:+.1f} to {found['interval'][1]:+.1f})")
    for arm, name in ((False, "without"), (True, "with")):
        mine = [row for row in rows if row["plugin"] == arm]
        errors = defaultdict(int)
        for row in mine:
            errors[row["error"]] += 1
        print(name, len(mine), "runs,", dict(errors), "| stopped by the plan's limit:", sum(row["limited"] > 0 for row in mine))


if __name__ == "__main__":
    command, source = sys.argv[1], Path(sys.argv[2])
    if command == "collect":
        collect(source, Path(sys.argv[3]))
    elif command == "summary":
        Path(sys.argv[3]).write_text(json.dumps(compare(read(source)), indent=2) + "\n")
    else:
        show(read(source))
