"""Turning read-backs into examples, and judging a ranker by what the engine keeps."""
from __future__ import annotations

import argparse
import json

import pytest

from oracle_vector_agent import cli, learning
from oracle_vector_agent.oracle.config import OracleConfig
from oracle_vector_agent.ranker import Result, evaluate, improves, is_better, read_back_examples


def cut(*refs, artifact_id=1):
    return {
        "artifact_id": artifact_id, "tool": "bash", "source": "cat a.log", "query": "why", "kept": [[1, 2]],
        "text": "a\nb\nc", "refs": [f"local://000001.log{ref}" for ref in refs],
    }


def test_only_narrow_read_backs_say_what_was_missed():
    [example] = read_back_examples([cut(":9-12", ":9-12", ":40-41", ":1-900", "")])
    assert example["gold"] == [(9, 12), (40, 41)]
    assert list(read_back_examples([cut(""), cut(":1-900")])) == []


def test_some_read_backs_are_held_out():
    examples = list(read_back_examples(cut(":1-2", artifact_id=i) for i in range(20)))
    assert sum(example["held_out"] for example in examples) == 4


def example():
    lines = [f"note {i} about something ordinary here" for i in range(200)]
    lines[120] = "retries stop after seven attempts"
    return {"query": "how many retries", "tool": "bash", "source": "./notes", "text": "\n".join(lines), "gold": [[121, 121]]}


class Ranker:
    temperature = 1.0

    def __init__(self, favourite):
        self.favourite = favourite

    def probabilities(self, query, documents):
        return [0.99 if document.startswith(self.favourite) else 0.01 for document in documents]


def test_a_ranker_is_judged_by_the_lines_that_stay():
    good, poor = evaluate(Ranker("retries stop"), [example()]), evaluate(Ranker("nothing"), [example()])
    assert good.recall == 1.0 and good.hits == 1.0 and 0 < good.size < 1
    assert poor.recall <= good.recall
    assert evaluate(Ranker("x"), [{**example(), "text": "short"}]) is None


def test_a_failing_ranker_is_not_scored():
    class Broken(Ranker):
        def probabilities(self, query, documents):
            raise RuntimeError("no memory")

    with pytest.raises(RuntimeError, match="ranker failed"):
        evaluate(Broken("x"), [example()])


def result(recall, size=0.2):
    return Result(examples=10, recall=recall, hits=recall, size=size, milliseconds=1)


def test_showing_more_is_not_ranking_better():
    assert is_better(result(0.6), result(0.5))
    assert not is_better(result(0.5), result(0.5))
    assert not is_better(result(0.9, size=0.5), result(0.5))


def test_misses_alone_do_not_prove_a_ranker_better():
    own = (result(0.5), result(0.1))
    assert improves(own, (result(0.6), result(0.6)))
    assert not improves(own, (result(0.59), result(0.6))), "worse on public examples"
    assert not improves(own, (result(0.7, size=0.3), result(0.6))), "shows more"
    assert not improves((result(0.1), result(0.1)), (result(0.7), result(0.6))), "learned nothing from the misses"


def test_training_waits_for_enough_misses(monkeypatch, capsys):
    monkeypatch.setattr(OracleConfig, "connect", lambda self: argparse.Namespace(close=lambda: None))
    monkeypatch.setattr(learning, "misses", lambda conn: [{**example(), "held_out": i % 5 == 0} for i in range(30)])
    assert learning.train(OracleConfig("u", "p", "h:1/s"), minimum=200, base=None) is None
    assert "30 misses collected so far, and training needs 200" in capsys.readouterr().out


def test_examples_from_a_file_count_as_misses(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_config", lambda args: OracleConfig("u", "p", "h:1/s"))
    monkeypatch.setattr(OracleConfig, "connect", lambda self: argparse.Namespace(close=lambda: None))
    monkeypatch.setattr(learning, "misses", lambda conn: [{**example(), "held_out": True}])
    path = tmp_path / "mine.jsonl"
    path.write_text(json.dumps({**example(), "held_out": False}) + "\n")
    assert cli.main(["ranker", "train", "--examples", str(path)]) == 1
    assert "2 misses collected so far" in capsys.readouterr().out


@pytest.mark.parametrize(("candidate", "chosen"), [(0.6, "NEW"), (0.4, "OLD")])
def test_compare_switches_only_to_a_better_model(candidate, chosen, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path))
    monkeypatch.delenv("ORACLE_VECTOR_AGENT_CONFIG", raising=False)
    config = OracleConfig(user="u", password="p", dsn="d", reranker_model="OLD")
    cli.write_config(config)
    monkeypatch.setattr(cli, "_config", lambda args: config)
    monkeypatch.setattr(OracleConfig, "connect", lambda self: argparse.Namespace(close=lambda: None))
    monkeypatch.setattr(cli, "OracleOnnxReranker", lambda conn, model_name: model_name)
    monkeypatch.setattr(cli, "load_missing_models", lambda conn, config: 0)
    monkeypatch.setattr(
        "oracle_vector_agent.ranker.evaluate", lambda name, examples: result({"OLD": 0.5, "NEW": candidate}[name])
    )
    (tmp_path / "examples.jsonl").write_text(json.dumps(example()) + "\n")
    arguments = ["ranker", "compare", "NEW", "--examples", str(tmp_path / "examples.jsonl"), "--use-if-better"]
    assert cli.main(arguments) == 0
    assert json.loads((tmp_path / "config.json").read_text())["reranker_model"] == chosen
    assert ("ranker use OLD" in capsys.readouterr().out) == (chosen == "NEW")
