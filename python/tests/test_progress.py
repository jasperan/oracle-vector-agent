"""Comparing runs in a real git repository, with a store in memory."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from oracle_vector_agent import progress, workspace
from oracle_vector_agent.conversation import call_context
from oracle_vector_agent.shaping.types import ShapeInput


class MemoryStore:
    def __init__(self) -> None:
        self.runs: dict = {}
        self.fixes: list[dict] = []

    def last_run(self, worktree, family):
        return self.runs.get((worktree, family))

    def save_run(self, session_id, worktree, family, state):
        then = datetime.now(timezone.utc) - timedelta(minutes=4)
        self.runs[worktree, family] = (json.loads(json.dumps(state)), then, session_id)

    def rename_project(self, old_worktree, old_project, worktree, project):
        self.runs = {(worktree if place == old_worktree else place, family): run for (place, family), run in self.runs.items()}
        for fix in self.fixes:
            if fix["project"] == old_project:
                fix["project"] = project

    def save_fix(self, project, failures, files, diff):
        self.fixes.append({"project": project, "failures": failures, "files": files, "diff": diff})

    def find_fix(self, project, name, error, *, any_name):
        for number, fix in reversed(list(enumerate(self.fixes))):
            for failure in fix["failures"]:
                if fix["project"] == project and failure["error"] == error and (any_name or failure["name"] == name):
                    return {**fix, "id": number, "name": failure["name"], "created_at": datetime(2026, 12, 20)}
        return None


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path / "home"))
    path = tmp_path / "repo"
    (path / "src").mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    (path / "src" / "money.py").write_text("def total(x):\n    return round(x)\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "start")
    return path


@pytest.fixture
def check(repo):
    store = MemoryStore()

    def run(failures: dict[str, str], *, passed=10, command="pytest", session="s", cwd=repo):
        lines = [f"FAILED {name} - {error}" for name, error in failures.items()]
        counts = [f"{len(failures)} failed"] * bool(failures) + [f"{passed} passed"]
        text = "\n".join([*lines, f"==== {', '.join(counts)} in 0.10s ===="])
        return progress.observe(ShapeInput(tool="bash", text=text, command=command, cwd=str(cwd)), session, store)

    run.store = store
    return run


ROUND = {"tests/test_money.py::test_round": "AssertionError: expected rounded total 10.01 but received 10.00"}
TAX = {"tests/test_tax.py::test_eu": "KeyError: 'eu'"}


def fix(repo, body="    return round(x, 2)\n"):
    (repo / "src" / "money.py").write_text("def total(x):\n" + body)


def test_the_first_run_and_clean_runs_say_nothing(check):
    assert check({}) == ""
    assert check({}) == ""


def test_changes_since_the_last_run(check, repo):
    check({**ROUND, **TAX, "tests/a.py::gone": "x"})
    fix(repo)
    note = check({"tests/test_tax.py::test_eu": "KeyError: 'uk'", **ROUND, "tests/a.py::added": "y"})
    assert note.split("\n") == [
        "[Compared with the last run, 4 minutes ago, 1 file changed: 3 → 3 failures]",
        "  No longer failing (1): tests/a.py::gone",
        "  New (1): tests/a.py::added",
        "  Still failing, other error (1): tests/test_tax.py::test_eu",
        "  Still failing, same error (1): tests/test_money.py::test_round",
    ]


def test_a_different_result_on_the_same_files_may_be_flaky(check, repo):
    check(ROUND)
    note = check({})
    assert "no file changed" in note and "may be flaky" in note
    assert not check.store.fixes


def test_a_targeted_run_only_speaks_for_its_tests(check, repo):
    check({**ROUND, **TAX})
    fix(repo)
    note = check({}, command="pytest tests/test_money.py")
    assert "1 → 0 failures" in note and "test_eu" not in note
    # The failure that run did not reach is still known afterwards.
    assert "Still failing, same error (1): tests/test_tax.py::test_eu" in check(TAX)


def test_a_wider_run_does_not_call_unknown_failures_new(check):
    check(ROUND, command="pytest tests/test_money.py")
    note = check({**ROUND, **TAX})
    assert "Not run last time (1): tests/test_tax.py::test_eu" in note and "New" not in note


def test_a_run_that_stopped_early_proves_nothing_fixed(check, repo):
    check({**ROUND, **TAX})
    fix(repo)
    note = check(TAX, command="pytest -x")
    assert "stopped early" in note and "No longer failing" not in note
    assert not check.store.fixes
    assert "No longer failing (1): tests/test_money.py::test_round" in check(TAX)


def test_missing_tests_are_pointed_out(check, repo):
    check(ROUND, passed=10)
    fix(repo)
    assert "4 fewer tests ran" in check({}, passed=7)


def test_another_session_is_named(check):
    check(ROUND, session="a")
    assert "4 minutes ago in another session" in check(ROUND, session="b")


def test_a_returning_error_shows_what_fixed_it(check, repo):
    check(ROUND)
    fix(repo)
    check({})
    fix(repo, "    return round(x)\n")
    note = check(ROUND)
    assert "Seen before: tests/test_money.py::test_round" in note and "2026-12-20" in note
    assert "  src/money.py\n  -    return round(x)\n  +    return round(x, 2)" in note
    # Shown when it comes back, not on every run after that.
    assert "Seen before" not in check(ROUND)


def test_a_vague_error_only_matches_its_own_test(check, repo):
    vague = "assert 1 == 2"
    check({"tests/a.py::one": vague})
    fix(repo)
    check({})
    assert "Seen before" not in check({"tests/a.py::other": vague})
    assert "Seen before" in check({"tests/a.py::other": vague, "tests/a.py::one": vague})
    specific = list(ROUND.values())[0]
    fix(repo, "    return x\n")
    check({**ROUND})
    fix(repo)
    check({})
    assert "in tests/test_money.py::test_round" in check({"tests/b.py::elsewhere": specific})


def test_a_wide_change_is_not_called_a_fix(check, repo):
    check(ROUND)
    for number in range(progress.MAX_FIX_FILES + 1):
        (repo / f"new_{number}.py").write_text("x = 1\n")
    assert "No longer failing" in check({})
    assert not check.store.fixes


def test_secrets_stay_out_of_fixes(check, repo):
    check(ROUND)
    (repo / ".env").write_text("API_KEY=abcdef123456\n")
    fix(repo, "    api_key = 'abcdef123456'\n    return round(x, 2)\n")
    check({})
    [saved] = check.store.fixes
    assert "abcdef123456" not in saved["diff"] and "[redacted]" in saved["diff"]
    assert ".env" not in saved["files"]


def test_a_snapshot_leaves_the_repository_alone(repo):
    (repo / "src" / "money.py").write_text("changed\n")
    (repo / "new.py").write_text("new\n")
    (repo / ".gitignore").write_text("build/\n")
    (repo / "build").mkdir()
    (repo / "build" / "out.txt").write_text("ignored\n")
    before = {p: p.read_bytes() for p in (repo / ".git").rglob("*") if p.is_file()}
    place = workspace.locate(str(repo / "src"))
    first = workspace.snapshot(place)
    assert {p: p.read_bytes() for p in (repo / ".git").rglob("*") if p.is_file()} == before
    assert workspace.snapshot(place) == first
    (repo / "new.py").unlink()
    (repo / "src" / "money.py").write_text("changed again\n")
    assert workspace.changed_files(place, first, workspace.snapshot(place)) == ["new.py", "src/money.py"]
    assert place.store.parent.stat().st_mode & 0o077 == 0


def test_worktrees_share_fixes_but_not_runs(check, repo, tmp_path):
    git(repo, "worktree", "add", "-q", str(tmp_path / "other"))
    check(ROUND)
    assert "Compared" not in check(ROUND, cwd=tmp_path / "other")
    fix(repo)
    check({})
    check({}, cwd=tmp_path / "other")
    assert "Seen before" in check(ROUND, cwd=tmp_path / "other")


def test_other_repositories_at_the_same_path_are_other_projects(check, repo, tmp_path, monkeypatch):
    check(ROUND)
    fix(repo)
    check({})
    # Another container: its own home, and another project at the same path.
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path / "home2"))
    repo.rename(tmp_path / "first")
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q")
    assert check(ROUND) == ""
    git(repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "another")
    note = check(ROUND)
    assert "Compared" in note and "Seen before" not in note


def test_a_clone_elsewhere_knows_the_fixes_but_not_the_last_run(check, repo, tmp_path, monkeypatch):
    check(ROUND)
    fix(repo)
    check({})
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path / "home2"))
    for name, options in (("clone", []), ("shallow", ["--depth=1"])):
        git(tmp_path, "clone", "-q", *options, f"file://{repo}", name)
        repo.rename(tmp_path / f"away-{name}")
        (tmp_path / name).rename(repo)
        note = check(ROUND)
        assert "Compared" not in note
        assert ("Seen before" in note) == (name == "clone")
        repo.rename(tmp_path / f"done-{name}")
        (tmp_path / f"away-{name}").rename(repo)


@pytest.mark.parametrize("known", [True, False])
def test_records_under_a_path_move_to_the_checkout_that_made_them(check, repo, known):
    place = workspace.locate(str(repo))
    check(ROUND)
    fix(repo)
    check({})
    # As version 0.5.0 left them.
    check.store.rename_project(place.worktree, place.project, str(repo), str(repo / ".git"))
    legacy = workspace._store(str(repo))
    place.store.rename(legacy if known else legacy.with_name("elsewhere"))
    note = check(ROUND)
    assert ("Compared" in note) == ("Seen before" in note) == known


def test_a_history_too_long_to_walk_falls_back_to_the_path(check, repo, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(workspace, "_too_long", set())
    check(ROUND)
    assert "Compared" in check(ROUND)
    assert workspace.locate(str(repo)).project.endswith(":" + str(repo / ".git"))


def test_outside_a_repository_nothing_is_recorded(check, tmp_path):
    (tmp_path / "plain").mkdir()
    assert check(ROUND, cwd=tmp_path / "plain") == "" and not check.store.runs


def test_the_ranker_is_asked_about_the_current_goal_first():
    messages = [
        {"role": "user", "content": "Fix the failing tests"},
        {"role": "assistant", "content": "All of them pass now."},
        {"role": "user", "content": "Now look at logins"},
    ]
    assert call_context(messages, "cat app.log").question == "Now look at logins"
    messages.append({"role": "assistant", "content": "The config is fine. " * 20 + "Next: why does refresh return 401?"})
    context = call_context(messages, "cat app.log", purpose="Reading the auth log")
    assert context.question.startswith("Reading the auth log")
    assert context.question.endswith("Next: why does refresh return 401? Now look at logins")
