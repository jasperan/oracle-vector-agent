"""Fine-tune the ranker on the cuts that were wrong, when the user asks for it.

Everything stays on this machine: misses come from the user's database, the
training runs here, and the new model goes into the same database. Only the
starting model and the public examples are downloaded.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .oracle import OracleArtifactStore, OracleConfig, OracleOnnxReranker, ensure_schema
from .oracle.config import home_dir
from .ranker import Result, evaluate, improves, read_back_examples, table
from .setup import RANKER_REPO, load_cached_ranker

LOCAL_REPO = "local/tool-output-ranker"
# The base already knows the public examples; it only has to keep them in mind.
PUBLIC_EXAMPLES = 1500
EPOCHS = 2
LEARNING_RATE = 1e-5
PUBLIC_TESTS = 300


def misses(conn: Any) -> list[dict[str, Any]]:
    ensure_schema(conn)
    return list(read_back_examples(OracleArtifactStore(conn).read_backs()))


def write_examples(path: Path, examples: list[dict[str, Any]]) -> None:
    # Tool output can contain secrets.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(example) + "\n" for example in examples)


def train(
    config: OracleConfig, *, minimum: int, base: str | None, more: list[dict[str, Any]] | None = None
) -> str | None:
    """Return the Oracle name of a better ranker, or ``None`` when there is none."""
    conn = config.connect()
    try:
        examples = misses(conn) + (more or [])
        held_out = [example for example in examples if example["held_out"]]
        if len(examples) < max(minimum, 1) or not held_out or len(held_out) == len(examples):
            print(
                f"{len(examples)} misses collected so far, and training needs {minimum}. "
                "They add up while your agents work; run this again later."
            )
            return None
        base, revision = _latest(base or RANKER_REPO)
        print(f"Training on {len(examples) - len(held_out)} misses, starting from {base} at {revision[:12]} ...")
        with tempfile.TemporaryDirectory() as work:
            out = Path(work)
            write_examples(out / "misses.jsonl", examples)
            _run_training(out, base, revision)
            hub = out / "hub"
            commit = (hub / f"models--{LOCAL_REPO.replace('/', '--')}" / "refs" / "main").read_text()
            name = f"TOOL_OUTPUT_RANKER_{commit[:8].upper()}"
            if load_cached_ranker(name, config, LOCAL_REPO, str(hub)) != 0:
                raise RuntimeError("the trained model could not be loaded into Oracle")
            public = [json.loads(line) for line in (out / "held-out.jsonl").read_text(encoding="utf-8").splitlines()]
            step = max(1, len(public) // PUBLIC_TESTS)
            if not _wins(conn, config.reranker_model, name, held_out, public[::step]):
                with conn.cursor() as cur:
                    cur.execute("BEGIN DBMS_VECTOR.DROP_ONNX_MODEL(:name, force => TRUE); END;", name=name)
                print("The new ranker is not better, so it was removed. Nothing changed.")
                return None
            saved = home_dir() / "rankers" / name
            shutil.copytree(hub / f"models--{LOCAL_REPO.replace('/', '--')}" / "snapshots" / commit, saved)
            print(f"Saved a copy: {saved}")
        return name
    finally:
        conn.close()


def _latest(repo: str) -> tuple[str, str]:
    from huggingface_hub import HfApi

    return repo, HfApi().model_info(repo).sha


def _run_training(out: Path, base: str, revision: str) -> None:
    project = Path(__file__).resolve().parents[2]
    script = project / "training" / "train_ranker.py"
    uv = os.environ.get("UV") or shutil.which("uv")
    if not script.exists() or not uv:
        raise RuntimeError("training needs uv and a checkout of the repository, not only the installed package")
    subprocess.run(
        [
            uv, "run", "--no-project", "--python", "3.12", "--with-editable", str(project),
            "--with", "torch==2.6.0", "--with", "transformers<5",
            "python", str(script), "--out", str(out), "--base", base, "--revision", revision,
            "--read-backs", str(out / "misses.jsonl"), "--public", str(PUBLIC_EXAMPLES),
            "--epochs", str(EPOCHS), "--learning-rate", str(LEARNING_RATE), "--quiet",
        ],
        check=True,
    )


def _wins(conn: Any, current: str, new: str, own: list[dict[str, Any]], public: list[dict[str, Any]]) -> bool:
    pairs: list[tuple[Result, Result]] = []
    for title, examples in (("Your misses, held out from training", own), ("Public examples", public)):
        results = {name: evaluate(OracleOnnxReranker(conn, model_name=name), examples) for name in (current, new)}
        if None in results.values():
            raise RuntimeError(f"nothing to compare: the engine shortens none of these: {title.lower()}")
        print(f"\n{title}:\n{table(results)}")
        pairs.append((results[new], results[current]))
    print()
    return improves(*pairs)
