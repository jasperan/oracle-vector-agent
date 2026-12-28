"""Run the README's example tool results through the engine and save what it did.

    python/.venv/bin/python docs/diagrams/measure.py            # uses the database in your config

Writes ``example.json``, which ``draw.py`` turns into the pictures. Nothing is stored in the database.
"""
from __future__ import annotations

import base64
import gzip
import json
import random
from pathlib import Path
from typing import Any

from oracle_vector_agent.documents import open_document
from oracle_vector_agent.images import MAX_LOSS, fit
from oracle_vector_agent.oracle import OracleConfig, OracleOnnxReranker
from oracle_vector_agent.scorer import BlendedScorer
from oracle_vector_agent.shaping import shape as engine
from oracle_vector_agent.shaping.types import CallContext, ShapeInput
from oracle_vector_agent.text import artifact_ref

HERE = Path(__file__).parent
ROOT = HERE.parents[1]


class Sink:
    def save(self, text: str, label: str) -> str:
        return artifact_ref(1)


def log() -> str:
    """An invented night of an online shop: 240 lines, most of them routine."""
    pick = random.Random(7)
    paths = ["/orders", "/cart", "/products", "/checkout", "/search", "/account"]
    events = {
        12: "INFO deploy 4.18 finished on 3 hosts",
        31: "INFO nightly backup started",
        58: "INFO ada changed her email address",
        77: "INFO nightly backup 6 of 14 GB written",
        96: "WARN cache is 91% full, evicting old entries",
        118: "INFO nightly backup finished, 14 GB in archive-7",
        139: "ERROR token refresh failed for ada: 401 unauthorized",
        163: "INFO new-checkout switched on by grace",
        188: "WARN slow query, 2140 ms, orders by customer",
        214: "INFO certificate renewed for shop.example.com",
    }
    lines, clock = [], 2 * 3600
    for number in range(1, 241):
        clock += pick.randint(9, 50)
        stamp = f"{clock // 3600:02}:{clock // 60 % 60:02}:{clock % 60:02}"
        path = f"{pick.choice(paths)}/{pick.randint(100, 999)}"
        routine = f"INFO GET {path} 200 {pick.randint(3, 60)} ms"
        if number % 9 == 0:
            routine = f"INFO worker {pick.randint(1, 4)} sent {pick.randint(2, 40)} emails"
        lines.append(f"{stamp} {events.get(number, routine)}")
    return "\n".join(lines)


def orders() -> str:
    """80 invented orders, one of which failed."""
    rows = [
        {"id": 4100 + i, "customer": f"customer-{i % 17}", "total_cents": 900 + 137 * i, "currency": "EUR", "status": "paid"}
        for i in range(80)
    ]
    rows[52]["status"] = "failed"
    return json.dumps(rows, indent=1)


def shape(conn: Any, tool: str, text: str, question: str, **target: str) -> dict[str, Any]:
    """One result, with the reason each line stayed."""
    seen: dict[str, Any] = {}
    select = engine.select_evidence

    def spy(lines, priorities, policy):
        out = select(lines, priorities, policy)
        end = max((i + 1 for i in range(len(lines)) if lines[i].strip()), default=0)
        always = policy.mandatory | set(range(policy.head_lines)) | set(range(end - policy.tail_lines, end))
        rule = [i for i in out if i in always]
        answer = [i for i in out if i not in always and priorities[i] >= policy.min_priority]
        beside = [i for i in out if i not in rule and i not in answer]
        for name, found in (("rule", rule), ("answer", answer), ("beside", beside)):
            seen[name] = [i + 1 for i in found]
        seen["scores"] = [round(value, 2) for value in priorities]
        return out

    engine.select_evidence = spy
    try:
        scorer = BlendedScorer(OracleOnnxReranker(conn))
        outcome = engine.shape_tool_result(ShapeInput(tool=tool, text=text, **target), CallContext(intent=question), scorer, Sink())
    finally:
        engine.select_evidence = select
    return {
        "question": question, **target, "lines": len(text.rstrip("\n").split("\n")), "chars": len(text),
        "out_chars": len(outcome.text), "out": outcome.text, **seen,
    }


def capture(name: str) -> str:
    """The real output of a public command or MCP server, from the benchmark."""
    return gzip.decompress((ROOT / f"benchmark/filters/captures/{name}.txt.gz").read_bytes()).decode("utf-8")


def workbook() -> dict[str, Any]:
    """An invented Excel file, opened for an agent that asked to read it."""
    path = HERE / "inputs/plan.xlsx"
    opened = open_document(ShapeInput(tool="read", text="", path=path.name, cwd=str(path.parent)))
    assert opened
    return {"path": path.name, "bytes": path.stat().st_size, "out_chars": len(opened.text), "out": opened.text}


def screenshot(name: str) -> dict[str, Any]:
    """The size a screenshot is sent at; ``None`` when it stays as it is, because letters would blur."""
    small = fit(base64.b64encode((HERE / f"inputs/{name}.png").read_bytes()).decode("ascii"), "claude-opus-4-7")
    return {"most_loss": MAX_LOSS, "sent": small and {"size": [small.width, small.height], "from": [small.original_width, small.original_height], "tokens": small.in_tokens, "out_tokens": small.out_tokens}}


def main() -> None:
    conn = OracleConfig.from_env().connect()
    text = lambda path: (ROOT / path).read_text(encoding="utf-8")  # noqa: E731
    source = "python/src/oracle_vector_agent/shaping/shape.py"
    cat = {"command": "cat app.log"}
    result = {
        "log": log().split("\n"),
        "report": shape(conn, "bash", text("docs/diagrams/pytest.txt"), "Find and fix the failing tests", command="pytest -v"),
        "plain": shape(conn, "bash", text("docs/diagrams/pytest-plain.txt"), "Find and fix the failing tests", command="pytest"),
        "backup": shape(conn, "bash", log(), "Did the nightly backup finish?", **cat),
        "checkout": shape(conn, "bash", log(), "Who switched on the new checkout?", **cat),
        "email": shape(conn, "bash", log(), "When did ada change her email address?", **cat),
        "https": shape(conn, "bash", log(), "Is our HTTPS still valid?", **cat),  # a miss: no word in common with the answer
        "json": shape(conn, "bash", orders(), "Which order failed?", command="curl -s localhost:8000/orders"),
        "source": shape(conn, "read", text(source), "How big is the budget for a test report?", path=source),
        "build": shape(conn, "bash", capture("docker_build_fail"), "Which Dockerfile step broke the image build, and why?", command="docker build -t app ."),
        "issues": shape(conn, "mcp", capture("mcp_github_0"), "Which of the open items are pull requests rather than issues?", command="mcp__github__list_issues"),
        "page": shape(conn, "mcp", capture("page_pypi"), "Open the release history", command="mcp__playwright__browser_snapshot"),
    }
    # The scores of thousands of lines, most of which no picture shows.
    for name in ("build", "issues", "page"):
        result[name].pop("scores", None)
    for name, r in result.items():
        if name != "log":
            print(f"{name:9} {r['lines']:4} lines {r['chars']:6} -> {r['out_chars']:5} chars")
    files = {"workbook": workbook(), "retina": screenshot("retina"), "dense": screenshot("dense")}
    assert files["retina"]["sent"] and not files["dense"]["sent"]
    (HERE / "example.json").write_text(json.dumps(result | files, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
