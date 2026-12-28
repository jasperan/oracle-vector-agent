"""Command-line interface for Oracle Vector Agent."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import Any

import oracledb

from . import workspace
from .compaction import DEFAULT_TARGET_TOKENS
from .oracle import OracleArtifactStore, OracleConfig, OracleOnnxReranker, ensure_schema
from .oracle.config import ENV_PREFIX, parse_price
from .oracle.store import CLI_SESSION, IMAGE_STEP
from .plugin import VectorAgent
from .scorer import DEFAULT_ALPHA, DEFAULT_TEMPERATURE
from .setup import cmd_doctor, cmd_exclude, cmd_setup, cmd_up, load_missing_models, set_after_hours, write_config
from .shaping.types import ShapeInput
from .worker import run_daemon, run_worker


def _config(args: argparse.Namespace) -> OracleConfig:
    return OracleConfig.from_dsn(args.dsn) if args.dsn else OracleConfig.from_env()


def open_agent(args: argparse.Namespace) -> VectorAgent:
    """Build the facade a command needs; heavy integrations stay opt-in."""
    return VectorAgent(
        _config(args),
        session_id=args.session,
        reranker_model=args.reranker_model,
        alpha=args.alpha,
        temperature=args.temperature,
        max_rerank_items=args.max_rerank_items,
        enable_vector=args.vector,
        enable_memory=args.memory,
    )


def _read_text(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8", errors="replace")


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str))


def cmd_spot(args: argparse.Namespace) -> int:
    lines = _read_text(args.path).split("\n")
    agent = open_agent(args)
    try:
        scores = agent.rank_items(lines, query=args.query)
    finally:
        agent.close()
    order = range(len(lines))
    if args.top:
        order = sorted(order, key=lambda i: scores[i], reverse=True)[: args.top]
    if args.json:
        _print_json([{"line": i + 1, "score": round(scores[i], 6), "text": lines[i]} for i in order])
    else:
        for i in order:
            print(f"{scores[i]:.4f} {i + 1:>6} {lines[i]}")
    return 0


def cmd_shape(args: argparse.Namespace) -> int:
    agent = open_agent(args)
    try:
        outcome = agent.shape(
            ShapeInput(tool=args.tool, text=_read_text(args.input), command=args.tool_command, path=args.path),
            intent=args.query,
        )
    finally:
        agent.close()
    if args.json:
        _print_json(dataclasses.asdict(outcome))
    else:
        print(outcome.text)
    return 0


def cmd_expand(args: argparse.Namespace) -> int:
    agent = open_agent(args)
    try:
        print(agent.read_artifact(args.ref)["text"])
    finally:
        agent.close()
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    messages = [json.loads(line) for line in _read_text(args.session_file).split("\n") if line.strip()]
    agent = open_agent(args)
    try:
        compacted, plan = agent.compact(messages, query=args.query, target_tokens=args.target)
    finally:
        agent.close()
    if args.json:
        _print_json({"plan": plan.summary(), "messages": compacted})
    else:
        print(" ".join(f"{key}={value}" for key, value in plan.summary().items()))
    return 0


def cmd_recall(args: argparse.Namespace) -> int:
    args.memory = True
    agent = open_agent(args)
    try:
        results = agent.recall(args.query, max_results=args.limit)
    finally:
        agent.close()
    if args.json:
        _print_json(results)
    else:
        for result in results:
            print(f"- {result['content'][:300]}")
    return 0


def _dollars(value: float) -> str:
    return f"${value:,.2f}" if abs(value) >= 1 else f"${value:.4f}"


# What each filter works on, in the words of `ova stats`.
_FILTERS = {
    "tests": "Test reports",
    "routine": "Installs, builds",
    "listing": "Listings",
    "window": "Logs and text",
    "outline": "Source files",
    "docs": "Documents",
    "document": "Documents",
    "notebook": "Notebooks",
    "structured": "JSON, tables",
    "unwrapped": "JSON, tables",
    "snapshot": "Web pages",
    "blobs": "Encoded files",
    IMAGE_STEP: "Pictures",
}


def _filter_rows(filters: list[dict[str, Any]]) -> list[str]:
    """What each filter saved, best first. Read-backs are not in it: they are of a result, not a filter."""
    saved: dict[str, list[int]] = {}
    for row in filters:
        # A note above a result is no cut.
        if label := _FILTERS.get(row["filter"]):
            total = saved.setdefault(label, [0, 0, 0])
            for index, key in enumerate(("events", "in_tokens", "out_tokens")):
                total[index] += row[key]
    rows = sorted(saved.items(), key=lambda item: item[1][2] - item[1][1])
    return [
        f"  {label:<18}{events:>8,}{before - after:>14,}{1 - after / before if before else 0:>7.0%}"
        for label, (events, before, after) in rows
    ]


def render_savings(stats: dict[str, Any], session_id: str | None = None) -> str:
    """Describe the savings for a person; ASCII, for any terminal."""
    scope = f"session {session_id}" if session_id else "all sessions"
    if not stats["events"]:
        return (
            f"No savings recorded for {scope} yet. They appear once a connected agent gets a long tool result.\n"
            "Nothing after a while? Run `oracle-vector-agent doctor`."
        )
    output = f"{stats['in_tokens']:,} -> {stats['out_tokens']:,} tokens"
    if stats["recalls"]:
        output += f", with {stats['recalled_tokens']:,} read back later"
    summary = [
        ("Tool output", output),
        ("Saved", f"{stats['saved_tokens']:,} tokens ({stats['reduction']:.0%})"),
    ]
    cost = f"about {_dollars(stats['saved_usd'])} less"
    if stats["sessions"] > 1:
        cost += f", {_dollars(stats['saved_usd'] / stats['sessions'])} per session ({stats['sessions']:,} sessions)"
    summary.append(("Task cost", cost))
    lines = [f"Oracle Vector Agent savings, {scope} since {stats['since']}", ""]
    lines += [f"  {label:<13}{value}" for label, value in summary]
    lines += ["", f"  {'Tool':<13}{'Results':>9}{'Shaped':>9}{'Before':>14}{'After':>14}{'Cut':>7}"]
    for row in stats["tools"]:
        cut = 1 - row["out_tokens"] / row["in_tokens"] if row["in_tokens"] else 0.0
        lines.append(
            f"  {row['tool'][:12]:<13}{row['events']:>9,}{row['shaped']:>9,}"
            f"{row['in_tokens']:>14,}{row['out_tokens']:>14,}{cut:>7.0%}"
        )
    if filters := _filter_rows(stats["filters"]):
        lines += ["", f"  {'What was cut':<18}{'Results':>8}{'Saved':>14}{'Cut':>7}", *filters]
    lines += [
        "",
        "Tokens are estimates from the length of the text and the model, 4 characters each where it is unknown.",
        "Cost counts each saved token once, as uncached input:",
        "later requests that would have sent it again add to it, extra steps by the agent reduce it.",
    ]
    if stats["unpriced_tokens"]:
        lines.append(
            f"{stats['unpriced_tokens']:,} saved tokens have no known model price and use "
            f"{_dollars(stats['input_price'])} per million.\n"
            f"Set yours with --input-price or {ENV_PREFIX}INPUT_PRICE."
        )
    return "\n".join(lines)


def cmd_stats(args: argparse.Namespace) -> int:
    conn = _config(args).connect()
    try:
        ensure_schema(conn)
        stats = OracleArtifactStore(conn).stats(args.session, price=args.input_price)
    finally:
        conn.close()
    if args.json:
        _print_json(stats)
    else:
        print(render_savings(stats, args.session))
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    agent = open_agent(args)
    try:
        _print_json({**agent.store.prune(args.days), "snapshots": workspace.forget_old(args.days)})
    finally:
        agent.close()
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from .benchmark import run_benchmark

    conn = _config(args).connect()
    try:
        report = run_benchmark(conn, reranker_model=args.reranker_model, tune=args.tune)
    finally:
        conn.close()
    if args.json:
        _print_json(report)
        return 0
    print(f"alpha={report['alpha']} temperature={report['temperature']} objective={report['objective']:.4f}")
    for case in report["cases"]:
        print("  " + " ".join(f"{k}={round(v, 3) if isinstance(v, float) else v}" for k, v in case.items()))
    return 0


def cmd_ranker_export(args: argparse.Namespace) -> int:
    from .learning import misses, write_examples

    conn = _config(args).connect()
    try:
        examples = misses(conn)
    finally:
        conn.close()
    write_examples(Path(args.out), examples)
    held_out = sum(example["held_out"] for example in examples)
    print(f"{args.out}: {len(examples)} misses, {held_out} of them held out for comparisons")
    return 0


def cmd_ranker_train(args: argparse.Namespace) -> int:
    from .learning import train

    more = []
    if args.examples:
        more = [json.loads(line) for line in Path(args.examples).expanduser().read_text(encoding="utf-8").splitlines()]
    model = train(_config(args), minimum=args.minimum, base=args.base, more=more)
    if model is None:
        return 1
    return cmd_ranker_use(argparse.Namespace(**{**vars(args), "model": model}))


def cmd_ranker_compare(args: argparse.Namespace) -> int:
    from .ranker import evaluate, is_better, table

    examples = [json.loads(line) for line in _read_text(args.examples).split("\n") if line.strip()]
    examples = [example for example in examples if example.get("held_out", True)][: args.limit]
    config = _config(args)
    current = args.reranker_model or config.reranker_model
    conn = config.connect()
    try:
        results = {name: evaluate(OracleOnnxReranker(conn, model_name=name), examples) for name in (current, args.model)}
    finally:
        conn.close()
    if None in results.values():
        raise ValueError(f"{args.examples} has no example that the engine shortens")
    print(table(results))
    better = is_better(results[args.model], results[current])
    print(f"\n{args.model} is {'better' if better else 'not better'} than {current} on these examples.")
    if better and args.use_if_better:
        return cmd_ranker_use(args)
    return 0


def cmd_ranker_use(args: argparse.Namespace) -> int:
    config = _config(args)
    chosen = dataclasses.replace(config, reranker_model=args.model)
    conn = config.connect()
    try:
        code = load_missing_models(conn, chosen)
    finally:
        conn.close()
    if code:
        return code
    write_config(chosen)
    print(f"New sessions rank with {args.model}. To go back: oracle-vector-agent ranker use {config.reranker_model}")
    if os.environ.get(f"{ENV_PREFIX}RERANKER_MODEL"):
        print(f"{ENV_PREFIX}RERANKER_MODEL is set and still wins over this.", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oracle-vector-agent",
        description="Shape large tool results and compact context for coding agents on Oracle AI Database",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    database = argparse.ArgumentParser(add_help=False)
    database.add_argument("--dsn", help="user/password@host:port/service; defaults to the saved config")
    database.add_argument("--reranker-model", help="Oracle mining model to rank with")
    agent = argparse.ArgumentParser(add_help=False, parents=[database])
    agent.add_argument("--session", default=CLI_SESSION, help="session id for artifacts and telemetry")
    agent.add_argument("--alpha", type=float, default=DEFAULT_ALPHA, help="reranker weight, 0 to 1")
    agent.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE, help="reranker sigmoid scale")
    agent.add_argument("--max-rerank-items", type=int, default=0, help="lines to rerank per call, 0 for all")
    agent.add_argument("--vector", action="store_true", help="use OracleVS recall for long lists")
    agent.add_argument("--memory", action="store_true", help="record context in Oracle Agent Memory")

    up = sub.add_parser("up", help="prepare the configured database, or start a local one")
    up.add_argument("--wait-timeout", type=int, default=900)
    up.add_argument("--reranker-model")
    up.add_argument("--embedder-model")
    up.set_defaults(func=cmd_up)

    setup = sub.add_parser("setup", help="configure an existing Oracle database")
    setup.add_argument("--dsn", help="user/password@host:port/service")
    setup.add_argument("--user")
    setup.add_argument("--host-dsn", help="host:port/service; password from ORACLE_VECTOR_AGENT_PASSWORD")
    setup.add_argument("--reranker-model")
    setup.add_argument("--embedder-model")
    setup.add_argument("--load-models", action="store_true", help="load missing ONNX models with onnx2oracle")
    setup.set_defaults(func=cmd_setup)

    sub.add_parser("doctor", help="check config, schema, and ONNX models").set_defaults(func=cmd_doctor)

    spot = sub.add_parser("spot", parents=[agent], help="rank the lines of a file or stdin")
    spot.add_argument("path", nargs="?", default="-")
    spot.add_argument("--query", required=True)
    spot.add_argument("--top", type=int, default=0)
    spot.add_argument("--json", action="store_true")
    spot.set_defaults(func=cmd_spot)

    shape = sub.add_parser("shape", parents=[agent], help="shape a tool result")
    shape.add_argument("--tool", required=True, help="bash, read, grep, ...")
    shape.add_argument("--command", dest="tool_command", help="the shell command that produced the text")
    shape.add_argument("--path", help="the file that was read")
    shape.add_argument("--input", default="-")
    shape.add_argument("--query", help="what you are looking for")
    shape.add_argument("--json", action="store_true")
    shape.set_defaults(func=cmd_shape)

    expand = sub.add_parser("expand", parents=[agent], help="print stored lines of a local:// reference")
    expand.add_argument("ref", help="for example local://000101.log:9-80")
    expand.set_defaults(func=cmd_expand)

    compact = sub.add_parser("compact", parents=[agent], help="compact a JSONL conversation")
    compact.add_argument("--session-file", required=True)
    compact.add_argument("--query")
    compact.add_argument("--target", type=int, default=DEFAULT_TARGET_TOKENS)
    compact.add_argument("--json", action="store_true")
    compact.set_defaults(func=cmd_compact)

    recall = sub.add_parser("recall", parents=[agent], help="search Oracle Agent Memory")
    recall.add_argument("query")
    recall.add_argument("--limit", type=int, default=8)
    recall.add_argument("--json", action="store_true")
    recall.set_defaults(func=cmd_recall)

    stats = sub.add_parser("stats", help="show the tokens and cost saved so far, over all sessions")
    stats.add_argument("--dsn", help="user/password@host:port/service; defaults to the saved config")
    stats.add_argument("--session", help="only this session")
    stats.add_argument(
        "--input-price", type=parse_price, help="USD per million input tokens where the model's price is unknown"
    )
    stats.add_argument("--json", action="store_true")
    stats.set_defaults(func=cmd_stats)

    prune = sub.add_parser("prune", parents=[agent], help="delete output and commands older than --days")
    prune.add_argument("--days", type=float, required=True)
    prune.set_defaults(func=cmd_prune)

    ranker = sub.add_parser("ranker", help="train a ranker on your misses, compare ranking models, switch between them")
    actions = ranker.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export", parents=[database], help="write the cuts that were wrong, for training")
    export.add_argument("--out", required=True)
    export.set_defaults(func=cmd_ranker_export)
    train = actions.add_parser("train", parents=[database], help="fine-tune the ranker on what your agents missed")
    train.add_argument("--base", help="ranker on Hugging Face to start from; default: the latest Tool Output Reranker")
    train.add_argument("--minimum", type=int, default=200, help="do not train on fewer misses than this")
    train.add_argument("--examples", help="also learn from this JSONL file, in the format of `ranker export`")
    train.set_defaults(func=cmd_ranker_train)
    compare = actions.add_parser("compare", parents=[database], help="measure a loaded model against the current one")
    compare.add_argument("model")
    compare.add_argument("--examples", required=True, help="JSONL from training or from `ranker export`")
    compare.add_argument("--limit", type=int, help="use only the first examples")
    compare.add_argument("--use-if-better", action="store_true", help="switch to the model when it wins")
    compare.set_defaults(func=cmd_ranker_compare)
    use = actions.add_parser("use", parents=[database], help="rank with another model; loads the known ones")
    use.add_argument("model")
    use.set_defaults(func=cmd_ranker_use)

    records = sub.add_parser("after-hours", help="describe database activity in omp sessions, for the After Hours viewer")
    records.add_argument("state", choices=("on", "off"))
    records.set_defaults(func=lambda args: set_after_hours(args.state == "on"))

    exclude = sub.add_parser("exclude", help="never shorten or store tool output from these directories; without one, list them")
    exclude.add_argument("directory", nargs="*")
    exclude.add_argument("--remove", action="store_true", help="include them again")
    exclude.set_defaults(func=cmd_exclude)

    worker = sub.add_parser("worker", parents=[agent], help="serve a harness adapter over stdio")
    worker.set_defaults(func=run_worker, max_rerank_items=40)

    daemon = sub.add_parser("daemon", parents=[agent], help="serve hook processes over a Unix socket")
    daemon.add_argument("--socket", required=True)
    daemon.add_argument("--idle", type=float, default=1800, help="seconds without requests before exit")
    daemon.set_defaults(func=run_daemon, max_rerank_items=40)

    bench = sub.add_parser("bench", parents=[database], help="run the shaping benchmark")
    bench.add_argument("--tune", action="store_true", help="also search alpha and temperature")
    bench.add_argument("--json", action="store_true")
    bench.set_defaults(func=cmd_bench)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (RuntimeError, ValueError, OSError, oracledb.Error) as exc:
        print(f"oracle-vector-agent: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
