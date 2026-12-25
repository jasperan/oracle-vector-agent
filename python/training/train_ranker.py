"""Fine-tune the line ranker on tool output, for use inside Oracle AI Database.

    cd python
    uv run --with 'torch==2.6.0' --with 'transformers<5' training/train_ranker.py --out ~/ova-ranker

Trains on two public datasets of tool output from coding agents, with the lines
that matter marked (both Apache-2.0): Squeez, and the SWE-Pruner Pro training
corpus. ``--read-backs`` adds examples from your own sessions, written by
``oracle-vector-agent ranker export``.

``--out`` receives the model in the layout of a Hugging Face cache, which
``onnx2oracle`` can load, and ``held-out.jsonl`` for ``ranker compare``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import time
from pathlib import Path

import torch
from huggingface_hub import hf_hub_download
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

from oracle_vector_agent.conversation import call_context
from oracle_vector_agent.ranker import gold_lines
from oracle_vector_agent.shaping.reads import strip_line_numbers
from oracle_vector_agent.shaping.shape import display_lines, line_view

DATASET = "KRLabsOrg/tool-output-extraction-swebench"
REVISION = "f7a861808a1bd40acb8c9e9ed858f5d3986568fe"
PRUNER_DATASET = "ayanami-kitasan/swe-pruner-pro-training-corpus"
PRUNER_REVISION = "6bd52ba1d430eebcd6262a4147c7243cb2e8dd1b"
MODEL_ID = "local/tool-output-ranker"
TOOLS = {"read_file": "read", "grep": "grep"}
# onnx2oracle gives the query this many tokens, two of them special.
QUERY_TOKENS = 62
DOCUMENT_TOKENS = 192
SEED = 7
# Enough to choose an epoch by when most examples are left out anyway.
QUICK_DEV = 200
# Some callers rank lines that stand alone, such as the steps of a conversation.
ALONE = 0.1
# A batch goes through the model in parts of this size, to fit small GPUs.
PART = 16


def squeez(split: str) -> list[dict]:
    """Load one split in the format of ``ranker export``."""
    path = hf_hub_download(DATASET, f"canonical_{split}.jsonl", repo_type="dataset", revision=REVISION)
    examples = []
    with open(path, encoding="utf-8") as handle:
        for row in map(json.loads, handle):
            examples.append(
                {
                    "query": row["query"],
                    "task": row["background_task"] or "",
                    "tool": TOOLS.get(row["tool_type"], "bash"),
                    "source": row["command"] or row["tool_type"],
                    "text": row["tool_output"],
                    "gold": [[span["start_line"], span["end_line"]] for span in row["gold_spans"]],
                }
            )
    return examples


# Squeez tests on tasks from these repositories, so nothing else may teach them.
SWE_BENCH = re.compile(
    r"astropy|django|matplotlib|seaborn|flask|requests|xarray|pylint|pytest|scikit-learn|sphinx|sympy", re.IGNORECASE
)
# What the harnesses of the corpus wrap around a task and a message.
_TASK = re.compile(r"<issue_description>\s*(.+?)\s*</issue_description>|Task Description:\s*(.+)", re.DOTALL)
_CALL = re.compile(r"^Tool call: \w+\(.*|<function=.*", re.DOTALL | re.MULTILINE)


def swe_pruner(split: str) -> list[dict]:
    """Load SWE-Pruner Pro, asking what the engine would have asked at that call.

    Its authors publish no split. Tasks go to one by a hash of their name, so
    all steps of a task stay together.
    """
    path = hf_hub_download(
        PRUNER_DATASET, "training_corpus_22k.jsonl", repo_type="dataset", revision=PRUNER_REVISION
    )
    examples = []
    with open(path, encoding="utf-8") as handle:
        for row in map(json.loads, handle):
            task_id = re.sub(r"^tw_|_(?:claude|gpt|gemini).*$", "", row["instance_id"])
            place = int(hashlib.sha256(task_id.encode()).hexdigest(), 16) % 100
            kept, total = row["kept_frags"] or [], row["total_lines"]
            if ("test" if place < 5 else "dev" if place < 8 else "train") != split:
                continue
            # Skeletons keep the shape of a file, not an answer. When most of an
            # output is kept, its lines hardly differ.
            if row["_skeleton"] or total < 20 or not 0 < len(kept) <= 0.6 * total or max(kept) > total:
                continue
            call = row["tool_call"] or {}
            arguments = call.get("arguments") or {}
            source = next((str(arguments[k]) for k in ("command", "keystrokes", "file_path", "path", "pattern") if arguments.get(k)), "")
            if split == "train" and SWE_BENCH.search(row["instance_id"]):
                continue
            messages = []
            for message in row["history"]:
                text = message.get("content")
                if message.get("role") not in ("user", "assistant") or not isinstance(text, str):
                    continue
                if task := _TASK.search(text):
                    text = task.group(1) or task.group(2)
                if text := _CALL.sub("", text).strip():
                    messages.append({"role": message["role"], "content": text})
            name = call.get("name", "")
            reads = name == "Read" or (name == "file_editor" and arguments.get("command") == "view")
            if name == "file_editor":
                source = str(arguments.get("path") or "")
            asked = call_context(messages, source).question
            # The labeller's own first sentence says what the agent wants.
            wants = re.split(r"(?<=[.;])\s", (row["_reasoning"] or "").strip(), maxsplit=1)[0]
            if not (asked or wants):
                continue
            examples.append(
                {
                    "query": asked or wants,
                    "wants": wants[:240],
                    "tool": "read" if reads else "grep" if name == "Grep" else "bash",
                    "source": source,
                    "text": row["tool_response"],
                    "gold": [[line, line] for line in kept],
                }
            )
    return examples


def lines_of(example: dict) -> list[str]:
    lines = display_lines(example["text"])
    stripped = strip_line_numbers(lines) if example["tool"] == "read" else None
    return stripped[0] if stripped else lines


def question(example: dict) -> str:
    """Vary the question the way agents do: a goal, a goal and a request, or a request."""
    roll = random.random()
    if example.get("wants"):
        return example["query"] if roll < 0.7 else example["wants"]
    task = example.get("task") or ""
    if not task or roll < 0.6:
        return example["query"]
    return f"{example['query']} {task}" if roll < 0.9 else task


def sample(examples: list[dict]) -> list[tuple[str, str, float]]:
    """Pick lines that answer the question, lines beside them, and lines from anywhere."""
    pairs = []
    for example in examples:
        lines = lines_of(example)
        gold = gold_lines(example)
        # Shown lines that nobody marked as wrong are neither good nor bad examples.
        skip = {i - 1 for first, last in example.get("kept", []) for i in range(first, last + 1)}
        present = [i for i in range(len(lines)) if lines[i].strip()]
        good = [i for i in present if i + 1 in gold]
        bad = [i for i in present if i + 1 not in gold and i not in skip]
        near = [i for i in bad if any(j + 1 in gold for j in range(i - 4, i + 5))]
        good = random.sample(good, min(10, len(good)))
        count = max(6, 2 * len(good))
        chosen = random.sample(near, min(count // 3, len(near))) + random.sample(bad, min(count, len(bad)))
        asked = question(example)
        for i in good + chosen:
            view = lines[i].strip() if random.random() < ALONE else line_view(lines, i)
            pairs.append((asked, view, float(i + 1 in gold)))
    random.shuffle(pairs)
    return pairs


class Pairs:
    """Builds ``[CLS] query [SEP] line [SEP]`` with the limits of the database model."""

    def __init__(self, tokenizer, device: str):
        self.tokenizer = tokenizer
        self.device = device

    def __call__(self, pairs: list[tuple]) -> dict[str, torch.Tensor]:
        def ids(texts: list[str], limit: int) -> list[list[int]]:
            found = self.tokenizer(texts, add_special_tokens=False, truncation=True, max_length=limit)
            return found["input_ids"]

        start, end = self.tokenizer.cls_token_id, self.tokenizer.sep_token_id
        queries, documents = ids([p[0] for p in pairs], QUERY_TOKENS), ids([p[1] for p in pairs], DOCUMENT_TOKENS)
        rows = [[start, *q, end, *d, end] for q, d in zip(queries, documents)]
        segments = [[0] * (len(q) + 2) + [1] * (len(d) + 1) for q, d in zip(queries, documents)]
        width = max(map(len, rows))

        def tensor(values: list[list[int]]) -> torch.Tensor:
            return torch.tensor([row + [0] * (width - len(row)) for row in values], device=self.device)

        return {
            "input_ids": tensor(rows),
            "token_type_ids": tensor(segments),
            "attention_mask": tensor([[1] * len(row) for row in rows]),
        }


@torch.no_grad()
def recall(model, encode: Pairs, examples: list[dict], share: float = 0.1) -> float:
    """Share of the marked lines among the best ``share`` of all lines."""
    model.eval()
    found = []
    for example in examples:
        lines = lines_of(example)
        present = [i for i in range(len(lines)) if lines[i].strip()]
        gold = gold_lines(example) & {i + 1 for i in present}
        if not gold:
            continue
        scores: list[float] = []
        for start in range(0, len(present), 4 * PART):
            batch = [(example["query"], line_view(lines, i)) for i in present[start : start + 4 * PART]]
            with torch.autocast(encode.device, enabled=encode.device == "cuda"):
                scores += model(**encode(batch)).logits[:, 0].float().tolist()
        best = sorted(range(len(present)), key=lambda k: -scores[k])[: max(len(gold), int(share * len(present)))]
        found.append(len(gold & {present[k] + 1 for k in best}) / len(gold))
    model.train()
    return sum(found) / len(found)


def save(model, tokenizer, out: Path) -> Path:
    """Write the model where ``huggingface_hub`` looks for a cached download."""
    root = out / "hub" / f"models--{MODEL_ID.replace('/', '--')}"
    staging = root / "staging"
    model.save_pretrained(staging)
    tokenizer.save_pretrained(staging)
    revision = hashlib.sha256((staging / "model.safetensors").read_bytes()).hexdigest()[:40]
    target = root / "snapshots" / revision
    target.parent.mkdir(exist_ok=True)
    if not target.exists():
        staging.rename(target)
    (root / "refs").mkdir(exist_ok=True)
    (root / "refs" / "main").write_text(revision)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base", default="cross-encoder/ms-marco-MiniLM-L-6-v2")
    parser.add_argument("--revision", help="commit of --base on Hugging Face")
    parser.add_argument("--quiet", action="store_true", help="skip the final test and how to load the model")
    parser.add_argument("--read-backs", type=Path, help="examples from `oracle-vector-agent ranker export`")
    parser.add_argument("--public", type=int, help="train on this many public examples instead of all")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--learning-rate", type=float, default=4e-5)
    args = parser.parse_args()

    random.seed(SEED)
    torch.manual_seed(SEED)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    out = args.out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    train, dev, test = (squeez(split) + swe_pruner(split) for split in ("train", "dev", "test"))
    print(f"{len(train)} public examples to train on, {len(dev)} to choose by, {len(test)} to test on", flush=True)
    random.Random(SEED).shuffle(test)
    with open(out / "held-out.jsonl", "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(example) + "\n" for example in test)
    if args.public:
        dev = random.sample(dev, min(QUICK_DEV, len(dev)))
    own_dev: list[dict] = []
    if args.read_backs:
        own = [json.loads(line) for line in args.read_backs.read_text(encoding="utf-8").splitlines()]
        own = [example for example in own if not example["held_out"]]
        own_dev, own = own[::8], [example for i, example in enumerate(own) if i % 8]
        # Without public examples it would forget them; without repeating them,
        # a few real misses would drown.
        train = random.sample(train, min(args.public or len(train), len(train)))
        train += own * max(1, min(10, len(train) // (4 * max(1, len(own)))))
        print(f"{len(own) + len(own_dev)} misses from your sessions, {len(train)} examples in all")

    def quality(model) -> float:
        score = recall(model, encode, dev)
        return (score + recall(model, encode, own_dev)) / 2 if own_dev else score

    tokenizer = AutoTokenizer.from_pretrained(args.base, revision=args.revision)
    model = AutoModelForSequenceClassification.from_pretrained(args.base, revision=args.revision, use_safetensors=True).to(device)
    encode = Pairs(tokenizer, device)
    print(f"{args.base}: recall in the top 10% of lines, dev {quality(model):.3f}", flush=True)

    pairs = sample(train)
    steps = args.epochs * (len(pairs) // args.batch)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.learning_rate, weight_decay=0.01)
    schedule = get_linear_schedule_with_warmup(optimizer, steps // 20, steps)
    scaler = torch.amp.GradScaler(device, enabled=device == "cuda")
    loss_of = torch.nn.BCEWithLogitsLoss()
    best = 0.0
    started = time.time()
    model.train()
    for epoch in range(args.epochs):
        for start in range(0, len(pairs) - args.batch + 1, args.batch):
            batch = pairs[start : start + args.batch]
            optimizer.zero_grad()
            for at in range(0, len(batch), PART):
                part = batch[at : at + PART]
                with torch.autocast(device, enabled=device == "cuda"):
                    logits = model(**encode(part)).logits[:, 0]
                    loss = loss_of(logits, torch.tensor([pair[2] for pair in part], device=device))
                scaler.scale(loss * len(part) / len(batch)).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            schedule.step()
        score = quality(model)
        print(f"epoch {epoch + 1}: dev {score:.3f}, {time.time() - started:.0f} s", flush=True)
        if score > best:
            best = score
            saved = save(model, tokenizer, out)
        pairs = sample(train)
    if args.quiet:  # The caller compares the models itself.
        return
    model = AutoModelForSequenceClassification.from_pretrained(saved).to(device)
    print(f"held-out test {recall(model, encode, test):.3f}; saved {saved}")
    print(
        "\nLoad it next to the current model, then compare the two:\n"
        f"  HF_HUB_OFFLINE=1 onnx2oracle load --from-huggingface {MODEL_ID} --cache-dir {out}/hub "
        "--task reranker --name TOOL_OUTPUT_RANKER --dsn user/password@host:port/service\n"
        f"  oracle-vector-agent ranker compare TOOL_OUTPUT_RANKER --examples {out}/held-out.jsonl --use-if-better"
    )


if __name__ == "__main__":
    main()
