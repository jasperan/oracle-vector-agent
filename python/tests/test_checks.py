"""Reading failures from check output, and refusing output that may be incomplete."""
from __future__ import annotations

import pytest

from oracle_vector_agent.shaping.checks import Check, covers, parse_check, parse_run, signature

PYTEST = """\
============ test session starts ============
FAILED tests/test_a.py::test_one[a b] - AssertionError: assert 1 == 2
ERROR tests/test_b.py::test_two - RuntimeError: no db
===== 1 failed, 7 passed, 1 error in 0.42s ====="""

UNITTEST = """\
F.
======================================================================
FAIL: test_sum (tests.test_a.TestSum.test_sum)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "a.py", line 3, in test_sum
AssertionError: 3 != 4

----------------------------------------------------------------------
Ran 2 tests in 0.001s

FAILED (failures=1)"""

GO = """\
--- FAIL: TestSplit (0.00s)
    --- FAIL: TestSplit/empty (0.00s)
        split_test.go:14: got [a], want []
FAIL
FAIL\texample.com/app/text\t0.004s
ok  \texample.com/app/store\t0.010s
FAIL"""

CARGO = """\
test money::rounds ... FAILED
test money::adds ... ok
---- money::rounds stdout ----
thread 'money::rounds' panicked at src/money.rs:9:5:
assertion `left == right` failed
test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
error: test failed, to rerun pass `--lib`"""

JEST = """\
FAIL src/sum.test.js
  ● math › adds numbers

    expect(received).toBe(expected)

Tests:       1 failed, 4 passed, 5 total"""

VITEST = """\
 FAIL  src/sum.test.ts > math > adds numbers
AssertionError: expected 3 to be 4
      Tests  1 failed | 4 passed (5)"""

NODE = """\
✖ adds numbers (1.2ms)
ℹ tests 3
ℹ fail 1
✖ failing tests:
test at a.test.mjs:3:1
✖ adds numbers (1.2ms)
  AssertionError [ERR_ASSERTION]: 3 !== 4"""

ESLINT = """\
/app/src/a.js
  3:7   error    'x' is assigned a value but never used  no-unused-vars
  9:1   warning  Unexpected console statement            no-console

✖ 2 problems (1 error, 1 warning)"""

RUSTC = """\
error[E0308]: mismatched types
 --> src/main.rs:4:18
  |
error: could not compile `app` (bin "app") due to 1 previous error"""


def run(text: str, command: str):
    check = parse_check(command)
    assert check is not None
    return parse_run(text.split("\n"), check)


@pytest.mark.parametrize(
    ("command", "text", "failures"),
    [
        (
            "uv run --extra dev pytest -q",
            PYTEST,
            {
                "tests/test_a.py::test_one[a b]": "AssertionError: assert 1 == 2",
                "tests/test_b.py::test_two": "RuntimeError: no db",
            },
        ),
        ("python -m unittest", UNITTEST, {"test_sum (tests.test_a.TestSum.test_sum)": "AssertionError: 3 != 4"}),
        ("go test ./...", GO, {"example.com/app/text.TestSplit/empty": "got [a], want []"}),
        ("cargo test", CARGO, {"money::rounds": "assertion `left == right` failed"}),
        ("npx jest", JEST, {"math › adds numbers": "expect(received).toBe(expected)"}),
        ("npm test", VITEST, {"src/sum.test.ts > math > adds numbers": "AssertionError: expected 3 to be 4"}),
        ("node --test", NODE, {"adds numbers": "AssertionError [ERR_ASSERTION]: 3 !== 4"}),
    ],
)
def test_test_runners(command, text, failures):
    assert run(text, command).failures == failures


@pytest.mark.parametrize(
    ("command", "text", "error"),
    [
        ("npx tsc --noEmit", "src/a.ts(3,5): error TS2322: Type 'x' is not assignable.", "TS2322 Type 'x' is not assignable."),
        ("mypy src", "a.py:3: error: Bad type  [arg-type]\nFound 1 error in 1 file (checked 2 files)", "Bad type  [arg-type]"),
        ("ruff check .", "a.py:3:5: F401 `os` imported but unused\nFound 1 error.", "F401 `os` imported but unused"),
        ("ruff check", "F401 [*] `os` imported but unused\n --> a.py:3:5\nFound 1 error.", "F401 [*] `os` imported but unused"),
        ("eslint .", ESLINT, "'x' is assigned a value but never used no-unused-vars"),
        ("cargo build", RUSTC, "[E0308]: mismatched types"),
        ("go vet ./...", "./a.go:3:5: undefined: x", "undefined: x"),
    ],
)
def test_diagnostics(command, text, error):
    assert list(run(text, command).failures.values()) == [error]


def test_a_problem_keeps_its_identity_when_its_line_moves():
    before = run("a.ts(3,5): error TS2304: Cannot find name 'x'.", "tsc")
    after = run("a.ts(90,1): error TS2304: Cannot find name 'x'.", "tsc")
    assert before.failures.keys() == after.failures.keys()
    twice = run("a.ts(3,5): error TS1005: no.\na.ts(4,5): error TS1005: no.", "tsc")
    assert len(twice.failures) == 2


@pytest.mark.parametrize(
    ("command", "text"),
    [
        ("pytest | tail -1", "1 failed, 7 passed in 0.42s"),
        ("pytest", PYTEST.replace("ERROR tests/test_b.py::test_two - RuntimeError: no db\n", "")),
        ("go test ./... | grep FAIL", GO),
        ("go test ./... > out.txt", GO),
        ("tsc | head -5", "a.ts(3,5): error TS2322: x"),
        ("pytest tests/test_c.py", PYTEST),
        ("pytest", "command not found: pytest"),
        ("tsc", "sh: tsc: not found"),
    ],
)
def test_output_that_may_be_incomplete_is_refused(command, text):
    assert run(text, command) is None


@pytest.mark.parametrize(
    ("command", "text"),
    [
        ("pytest | tail -1", "8 passed in 0.42s"),
        ("tsc --noEmit", ""),
        ("npm run typecheck", "\n> app@1.0.0 typecheck\n> tsc --noEmit\n"),
        ("mypy .", "Success: no issues found in 3 source files"),
        ("ruff check", "All checks passed!"),
        ("cargo check", "    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.1s"),
        ("go build ./...", "(no output)"),
    ],
)
def test_clean_runs(command, text):
    assert run(text, command).failures == {}


@pytest.mark.parametrize(
    "command", ["cat pytest.out", "grep -r pytest .", "pip install pytest", "npm install", "make", "git log --grep=pytest",
                "pytest a.py; mypy ."]
)
def test_commands_that_are_not_one_check(command):
    assert parse_check(command) is None


def test_commands_that_differ_only_in_display_are_one_family():
    plain = parse_check("pytest")
    for command in ("pytest -q", "timeout 60 .venv/bin/python -m pytest -vv --tb=short 2>&1 | tail -40", "CI=1 uv run pytest ."):
        assert (parse_check(command).family, parse_check(command).targets) == (plain.family, ("",))
    assert parse_check("cd api && pytest").family != plain.family
    assert parse_check("pytest -k money").family != plain.family


def test_targets():
    check = parse_check("pytest ./tests/test_a.py tests/unit/")
    assert check == Check("pytest", ("tests/test_a.py", "tests/unit"), "pytest")
    assert covers(check.targets, "tests/test_a.py::test_x") and covers(check.targets, "tests/unit/test_b.py::test_y")
    assert not covers(check.targets, "tests/test_ab.py::test_x")
    assert covers(("a.py::test_x",), "a.py::test_x[1]") and not covers(("a.py::test_x",), "a.py::test_xy")


def test_runs_that_stop_early_are_partial():
    assert run(PYTEST, "pytest -x").partial
    assert run(CARGO, "cargo test").partial and not run(CARGO, "cargo test --no-fail-fast").partial


def test_signatures_ignore_what_changes_between_occurrences():
    assert signature("KeyError: 0x7f3a at /tmp/a1/x.py line 12") == signature("KeyError: 0x11 at /var/b/y.py line 9")
    assert signature("KeyError: 'plan'") != signature("KeyError: 'user'")
