"""Turn a Harbor job into one row per run, and compare the two arms.

    python benchmark/terminal_bench/report.py collect JOB_DIR rows.jsonl
    python benchmark/terminal_bench/report.py show rows.jsonl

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


def show(file: Path) -> None:
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    tasks = defaultdict(lambda: ([], []))
    for row in rows:
        row["tokens_in"] = row["input"] + row["cache_read"] + row["cache_write"]
        row["new_input"] = row["input"] + row["cache_write"]
        tasks[row["task"]][row["plugin"]].append(row)
    both = {task: arms for task, arms in tasks.items() if arms[0] and arms[1]}
    print(f"{len(rows)} runs, {len(both)} tasks with runs of both kinds")

    def means(measure: str) -> list[tuple[float, float]]:
        return [tuple(sum(row[measure] or 0 for row in arm) / len(arm) for arm in arms) for arms in both.values()]

    def interval(pairs, statistic) -> tuple[float, float]:
        rng = random.Random(0)
        drawn = sorted(statistic(rng.choices(pairs, k=len(pairs))) for _ in range(10_000))
        return drawn[250], drawn[9750]

    average = lambda pairs, arm: sum(pair[arm] for pair in pairs) / len(pairs)
    solved = means("solved")
    points = lambda pairs: 100 * (average(pairs, 1) - average(pairs, 0))
    low, high = interval(solved, points)
    print(f"{'solved':12} {average(solved, 0):10.1%} {average(solved, 1):10.1%} {points(solved):+6.1f} points ({low:+.1f} to {high:+.1f})")
    for measure in ("cost", "seconds", "requests", "tokens_in", "new_input", "output"):
        pairs = means(measure)
        change = lambda pairs: 100 * (average(pairs, 1) / average(pairs, 0) - 1)
        low, high = interval(pairs, change)
        print(f"{measure:12} {average(pairs, 0):10,.4g} {average(pairs, 1):10,.4g} {change(pairs):+6.1f}% ({low:+.1f} to {high:+.1f})")
    for arm, name in ((False, "without"), (True, "with")):
        mine = [row for row in rows if row["plugin"] == arm]
        errors = defaultdict(int)
        for row in mine:
            errors[row["error"]] += 1
        print(name, len(mine), "runs,", dict(errors), "| stopped by the plan's limit:", sum(row["limited"] > 0 for row in mine))


if __name__ == "__main__":
    if sys.argv[1] == "collect":
        collect(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        show(Path(sys.argv[2]))
