"""Filters for terminals, MCP results, and files. None of these needs a database."""
from __future__ import annotations

import base64
import io
import json
import random
import re
import time
import zipfile

import pytest

from oracle_vector_agent.documents import open_document
from oracle_vector_agent.images import fit, takes_high_resolution, tokens
from oracle_vector_agent.shaping.shape import shape_tool_result
from oracle_vector_agent.shaping.types import CallContext, ShapeInput


class Sink:
    text = ""

    def save(self, text: str, label: str) -> str:
        self.text = text
        return "local://000001.log"


def shape(text, *, intent="", **fields):
    """Shape a text; return the outcome and what was stored."""
    sink = Sink()
    return shape_tool_result(ShapeInput(text=text, **fields), CallContext(intent=intent), None, sink), sink.text


def cited(shown: str, stored: str, pattern: str) -> str:
    """The stored lines that a marker in the shown text points at."""
    match = re.search(pattern + r".*?lines? (\d+)(?:-(\d+))?", shown)
    assert match, f"no marker for {pattern!r} in:\n{shown}"
    first, last = int(match[1]), int(match[2] or match[1])
    return "\n".join(stored.split("\n")[first - 1 : last])


# --- Terminal -------------------------------------------------------------------

DOWNLOADS = "\n".join(f"Collecting package-{i}\n  Downloading package_{i}-1.{i}-py3-none-any.whl (12 kB)" for i in range(40))


def test_an_install_keeps_only_its_news():
    out, _ = shape(f"{DOWNLOADS}\nSuccessfully installed package-1-1.1", tool="bash", command="cd api && pip install -r r.txt")
    assert out.steps == ["routine"]
    assert out.text.split("\n")[:2] == ["… [lines 1-80 omitted: 80 downloads]", "Successfully installed package-1-1.1"]


@pytest.mark.parametrize(
    "news",
    [
        "  Getting requirements to build wheel: finished with status 'error'",
        "ERROR: No matching distribution found for left-pad==9",
        "#9 ERROR: process \"/bin/sh -c make\" did not complete successfully: exit code: 2",
        "Err:7 http://deb.debian.org/debian bookworm InRelease",
        "> Task :app:compileJava FAILED",
        "E: Unable to locate package libfoo-dev",
        "The following packages will be REMOVED:",
        "error[E0432]: unresolved import `nosuch`",
        "npm error code ERESOLVE",
        "ruff.....................................................................Failed",
    ],
)
def test_a_line_with_news_is_never_routine(news):
    out, _ = shape(f"{DOWNLOADS}\n{news}\n{DOWNLOADS}", tool="bash", command="./setup.sh")
    assert news in out.text.split("\n")


def test_routine_lines_are_found_behind_the_clock_of_a_build_step():
    steps = "\n".join(f"#7 {i}.123 Unpacking lib{i} (1.{i}) ..." for i in range(60))
    out, _ = shape(f"#7 [2/3] RUN apt-get install x\n{steps}\n#7 61.0 E: disk full", tool="bash", command="docker build .")
    assert "60 unpacked packages" in out.text and "#7 61.0 E: disk full" in out.text


def test_a_ci_log_is_read_without_the_name_on_every_line():
    log = [f"passed step {i} of the setup, nothing to see" for i in range(60)] + ["FAILED tests/test_a.py::test_b - ValueError: bad"]
    text = "\n".join(
        f"{job}\tRun tests\t2026-12-28T05:19:45.{i:07d}Z {line}" for job in ("linux", "windows") for i, line in enumerate(log)
    )
    out, stored = shape(text, tool="bash", command="gh run view 1 --log-failed")
    shown = out.text.split("\n")
    # The time of each step says how long it took.
    assert [line for line in shown if line.startswith("==")] == [
        f"== {job} / Run tests (05:19:45 to 05:19:45)" for job in ("linux", "windows")
    ]
    assert shown.count(log[-1]) == 2
    assert stored == text


@pytest.mark.parametrize("line", ["b4: Reading your prompt is called prefill", "┡━━━━━━━╇━━━━━━━┩", "api   ██████████ 45", "npm notice filename: a-1.0.tgz"])
def test_content_that_looks_like_progress_stays(line):
    out, _ = shape(f"{DOWNLOADS}\n{line}\n{DOWNLOADS}", tool="bash", command="./report.sh")
    assert line in out.text.split("\n")


def test_a_file_that_quotes_an_install_is_content():
    text = "# Install log\n\n" + DOWNLOADS
    out, _ = shape(text, tool="read", path="notes.md")
    assert "downloads]" not in out.text


@pytest.mark.parametrize("cause", ["ModuleNotFoundError: No module named 'x'", "pip._impl.BackendUnavailable: Cannot import 'y'"])
def test_a_long_traceback_ends_with_its_cause(cause):
    frames = "\n".join(f'  File "/usr/lib/python3/module_{i}.py", line {i}, in call_{i}\n    return inner_{i}()' for i in range(80))
    text = f"starting\nTraceback (most recent call last):\n{frames}\n{cause}\n" + "\n".join(f"cleanup {i}" for i in range(80))
    out, _ = shape(text, tool="bash", command="python run.py", intent="why does it stop")
    assert out.steps and cause in out.text


def commit(i: int) -> str:
    sha = f"{i:08x}{'0' * 32}"
    return f"commit {sha}\nAuthor: Ann <ann@example.com>\nDate:   Thu Nov {i % 28 + 1} 01:21:56 2026 -0800\n\n    Change number {i}\n\n    {f'Because of reason {i}. ' * 40}\n"


def test_a_long_git_log_shows_every_commit():
    out, stored = shape("\n".join(map(commit, range(30))), tool="bash", command="git log -30")
    assert out.steps == ["listing"]
    assert all(f"Change number {i}" in out.text for i in range(30))
    line = next(row for row in out.text.split("\n") if "Change number 17" in row).split("|")
    assert stored.split("\n")[int(line[0]) - 1] == f"commit {17:08x}{'0' * 32}" and line[2] == "2026-11-18"


def test_a_terminal_table_keeps_the_names():
    rows = [f"{i:012x}   registry.example.com/team/service-{i:<4} \"/bin/run --port=…\"   {i} hours ago   Up {i} hours   0.0.0.0:{8000 + i}->80/tcp   svc-{i}" for i in range(10, 60)]
    header = "CONTAINER ID   IMAGE" + " " * 34 + "COMMAND               CREATED        STATUS        PORTS                  NAMES"
    out, _ = shape("\n".join([header, *rows]), tool="bash", command="docker ps", intent="is svc-42 up")
    assert out.steps == ["listing"] and "NAMES" in out.text.split("\n")[0]
    assert "svc-42" in out.text


@pytest.mark.parametrize(
    "line",
    [
        "checking for OpenSSL... no",
        "-- Looking for CUDA - not found",
        "-- Performing Test HAVE_AVX2 - Failed",
        "npm warn deprecated xmldom@0.6.0: CRITICAL security vulnerability, remote code execution",
        'invoke-rc.d: initscript postgresql, action "start" failed.',
        "invoke-rc.d: policy-rc.d denied execution of start.",
        "> Task :app:test SKIPPED",
        "Epoch 13: 100%|██████████| 500/500 [01:23<00:00,  6.0it/s, loss=nan, val_acc=0.63]",
        "Collecting metrics from db3: replication lag 2100s, 0 rows",
        "Epoch 13 loss=nan: 100%|██████████| 500/500 [01:23<00:00,  6.0it/s]",
        "tenant-7 ██████████████████ 87% 487GB/500GB",
        "[notice] job 7 failed: disk full",
        "-- Looking for libpq - NOTFOUND",
        "-- Checking for OpenSSL - disabled",
        "checking for zlib... none",
        "checking whether TLS works... skipped",
        "/dev/sda ████████████████ 80% 40GB used",
    ],
)
def test_news_that_starts_like_a_routine_line_stays(line):
    out, _ = shape(f"{DOWNLOADS}\n{line}\n{DOWNLOADS}", tool="bash", command="./provision.sh")
    assert line in out.text.split("\n")


@pytest.mark.parametrize(
    "line",
    [
        "     ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 5.1/5.1 MB 56.1 MB/s eta 0:00:00",
        " 45%|████▌     | 136/300 [00:00<00:00, 296.16query/s]",
        "[=======>          ]  45%",
        "npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported",
        "-- Looking for pthread.h - found",
        "-- Looking for pthread.h",
        "-- Check for working C compiler: /usr/bin/cc - skipped",
        "checking for gcc... gcc",
        "checking for a BSD-compatible install... /usr/bin/install -c",
        "checking whether the C compiler works... yes",
        "[notice] A new release of pip is available: 24.0 -> 25.1",
        "debconf: unable to initialize frontend: Dialog",
    ],
)
def test_lines_that_say_nothing_are_routine(line):
    out, _ = shape(f"{DOWNLOADS}\n{line}\n{DOWNLOADS}", tool="bash", command="./provision.sh")
    assert line not in out.text


def test_short_package_names_are_names():
    log = "\n".join(f"go: downloading github.com/org/mod{i} v1.{i}.0" for i in range(40)) + "\ngo: downloading github.com/gin-gonic/gin v1.10.0"
    out, _ = shape(log + "\ngo: downloading github.com/lib/pq v1.2.3", tool="bash", command="go mod download", intent="which version of pq?")
    assert "github.com/lib/pq v1.2.3" in out.text and "gin-gonic" not in out.text


# --- JSON and MCP ---------------------------------------------------------------


def test_nothing_that_comes_with_a_text_is_lost():
    code = "\n".join(f"value_{i} = compute({i})" for i in range(400))
    said = {"content": code, "next_page_url": "https://api.example.com/file?cursor=abc123", "html_url": "https://example.com/file",
            "warning": "Result truncated. " + "Only the first part is included. " * 12}
    out, stored = shape(json.dumps(said), tool="mcp", command="mcp__x__get_file")
    assert "cursor=abc123" in out.text and "warning=Result truncated." in out.text and "links html_url" in out.text
    assert all(value in stored for value in said.values())
    assert "next_page_url: https://api.example.com/file?cursor=abc123" in cited(out.text, stored, "With the text came")
    # Too short to cut: then all of it is shown.
    out, stored = shape(json.dumps(said | {"content": 'say "hi"\n' * 30 + "x" * 900}), tool="mcp", command="mcp__x__get_file")
    assert not stored and "https://example.com/file" in out.text and said["warning"].strip() in out.text


def test_a_result_that_comes_twice_is_read_once():
    rows = json.dumps([{"name": f"service-{i}", "state": "down" if i == 40 else "up", "note": "words " * 30} for i in range(60)], indent=2)
    for again in ({"content": rows}, json.loads(rows)):
        text = f"{rows}\n```json\n{json.dumps(again, indent=2)}\n```\n"
        out, stored = shape(text, tool="bash", command="mcp-ops list_services", intent="which service is down")
        assert out.steps == ["structured"] and "service-40|down" in out.text
        assert stored == text
        assert cited(out.text, stored, "The same follows as JSON").startswith("```json\n")
    # Another block is not the same again.
    out, _ = shape(f"{rows}\n```json\n{json.dumps({'error': 'quota exceeded'})}\n```\n", tool="bash", command="mcp-ops list_services")
    assert "quota exceeded" in out.text


def test_lines_are_right_when_a_text_comes_with_a_picture():
    picture = base64.b64encode(random.Random(4).randbytes(40_000)).decode()
    log = "\n".join(f"12:00:{i % 60:02} {'ERROR disk is full' if i == 250 else f'INFO request {i}'}" for i in range(399))
    for said in ({"text": log, "screenshot": picture}, {"screenshot": picture, "text": log}):
        out, stored = shape(json.dumps(said), tool="mcp", command="mcp__x__run")
        assert picture in stored and "ERROR disk is full" in out.text
        assert stored.split("\n")[250] == "12:00:10 ERROR disk is full"
        gap = re.search(r"\[lines (\d+)-250 omitted", out.text) or re.search(r"\[lines (\d+)-2\d\d omitted", out.text)
        assert gap and int(gap[1]) <= 250


def test_two_files_of_one_size_keep_their_places():
    pick = random.Random(5)
    first, second = (base64.b64encode(pick.randbytes(3100)).decode() for _ in range(2))
    lines = "\n".join(f"line {i} of the report" for i in range(300))
    out, stored = shape(json.dumps({"thumb": first, "content": f"{lines}\nFILE {second}\nend"}), tool="mcp", command="mcp__x__get")
    assert f"FILE {second}\nend" in stored and f"thumb: {first}" in stored
    assert "thumb=[Base64 data, 3 KB]" in out.text and "\ue0f7" not in out.text


def test_notes_name_the_lines_of_what_is_stored():
    rows = json.dumps([{"id": i, "title": f"Issue {i}", "text": "words " * 40} for i in range(80)])
    text = f"{rows}\n```json\n{json.dumps({'content': rows})}\n```"
    out, stored = shape(text, tool="bash", command="mcp-github list_issues")
    assert cited(out.text, stored, "The same follows as JSON").startswith("```json")
    assert int(re.search(r"Full output: \S+:1-(\d+)$", out.text)[1]) == stored.count("\n") + 1

    code = "\n".join(f"value_{i} = compute({i})" for i in range(400))
    inner = json.dumps({"content": code, "warning": "partial"})
    out, stored = shape(f"{inner}\n```json\n{json.dumps({'content': inner})}\n```", tool="mcp", command="mcp__x__get")
    assert cited(out.text, stored, "The same follows as JSON").startswith("```json")
    assert cited(out.text, stored, "With the text came") == "warning: partial"


def test_small_objects_and_empty_fields_are_accounted_for():
    said = {"workspaces": [{"name": "prod", "id": "ws_81f"}, {"name": "dev", "id": "ws_77c"}],
            "services": [{"name": "db", "healthy": False}, {"name": "api", "healthy": True, "exit_code": 1}],
            "merged_at": None, "auto_merge": None, "body": "<!-- DO NOT MERGE before 42 -->\nAdds a thing.",
            "log": [f"entry {i} {'x' * 60}" for i in range(90)]}
    out, _ = shape(json.dumps(said), tool="mcp", command="mcp__x__pr", intent="when was it merged?")
    assert "prod (id: ws_81f)" in out.text and "db (healthy: false)" in out.text and "exit_code: 1" in out.text
    assert "merged_at: null" in out.text and "Empty: merged_at, auto_merge" in out.text
    assert "DO NOT MERGE before 42" in out.text
    started = time.perf_counter()
    shape(json.dumps([{"id": i, "body": "<!--" * 16_000} for i in range(3)]), tool="mcp", command="mcp__x__pr")
    assert time.perf_counter() - started < 1


def test_a_named_object_keeps_how_it_went():
    checks = [{"name": "lint", "conclusion": "success"}, {"name": "test", "conclusion": "failure"}]
    out, _ = shape(json.dumps({"pr": 7, "checks": checks, "notes": [f"note {i} {'x' * 80}" for i in range(80)]}), tool="mcp", command="mcp__x__pr")
    assert "test (conclusion: failure)" in out.text
    out, _ = shape(json.dumps([{"pr": i, "checks": checks, "text": "words " * 90} for i in range(30)]), tool="mcp", command="mcp__x__prs")
    assert "test (conclusion: failure)" in out.text


def test_hidden_and_shared_columns_are_named():
    rows = [{"host": f"h{i}", **{f"c{n}": "x" for n in range(26)}, "maintenance_mode": "ENABLED", "load": i} for i in range(40)]
    out, _ = shape(json.dumps(rows), tool="mcp", command="mcp__x__hosts", intent="which hosts are in maintenance?")
    assert "maintenance_mode=ENABLED" in out.text
    assert {f"c{n}" for n in range(26)} <= set(re.findall(r"\bc\d+\b", out.text))

    rows = [{"name": f"pkg-{i}", "updated_at": f"2026-01-{i + 1:02}", "pushed_at": f"2026-01-{i + 1:02}", "node_id": f"N{i}",
             "published_at": "2019-06-05" if i == 4 else f"2026-01-{i + 1:02}", **{f"note{n}": f"{i} words " * 30 for n in range(4)}} for i in range(20)]
    out, _ = shape(json.dumps(rows), tool="mcp", command="mcp__x__packages", intent="when was pkg-4 published?")
    assert "2019-06-05" in next(line for line in out.text.split("\n") if "pkg-4" in line)
    assert "pushed_at (= updated_at)" in out.text and "node_id" in out.text


def test_arrays_side_by_side_become_a_table():
    hours = [f"2026-12-{10 + i // 24}T{i % 24:02}:00" for i in range(240)]
    text = json.dumps({"zone": "UTC", "hourly": {"time": hours, "temperature": [i / 4 for i in range(240)], "rain": [0] * 239 + [55]}})
    out, _ = shape(text, tool="bash", command="curl weather", intent="when does it rain")
    # The rain of an hour stands far from the hour.
    assert "side by side: time (lines 4-245), temperature (lines 246-487), rain (lines 488-729)" in out.text
    assert "omitted: line" not in out.text
    assert "2026-12-19T23:00|59.75|55" in out.text
    names = {f"{kind}_tests": [f"test_{kind}_{i} {'x' * 40}" for i in range(60)] for kind in ("failed", "skipped")}
    out, _ = shape(json.dumps(names), tool="mcp", command="mcp__ci__report")
    assert "side by side" not in out.text


def test_a_wide_or_sparse_table_is_quick():
    rows = [{f"k{i}_{j}": f"value {j}" for j in range(5)} for i in range(400)]
    text = "1" * 2000 + "█" * 5000
    started = time.perf_counter()
    out, _ = shape(json.dumps(rows), tool="mcp", command="mcp__x__maps")
    assert "more" in out.text
    shape("\n".join([f"line {i}" for i in range(60)] + [text, "." * 20_000]), tool="bash", command="./chart.sh")
    assert time.perf_counter() - started < 3


@pytest.mark.parametrize("indent", [None, 1, 2])
@pytest.mark.parametrize("seed", range(6))
def test_every_line_number_points_at_its_place(seed, indent):
    pick = random.Random(seed)
    rows = [{"id": f"id-{i}", "title": f"título \"{i}\" \\ 漢", "tags": [{"name": "a", "color": "b"}] * pick.randrange(3),
             "owner": {"login": f"u{i}", "url": f"https://x.example/{i}"}, "body": "word\n" * pick.randrange(200)} for i in range(pick.randrange(20, 60))]
    text = json.dumps({"page": 1, "data": {"rows": rows}, "after": "end"}, indent=indent, ensure_ascii=bool(seed % 2))
    out, stored = shape(text, tool="mcp", command="mcp__x__rows")
    original = (stored or text).split("\n")
    numbered = re.findall(r"^\s*(\d+)\|(id-\d+)\|", out.text, re.MULTILINE)
    assert len(numbered) > 5
    for line, name in numbered:
        assert name in "\n".join(original[int(line) - 1 : int(line) + 2])
    for first, last in re.findall(r"rows \d+-\d+ omitted: lines (\d+)-(\d+)", out.text):
        assert original[int(first) - 1].strip() in ("{", "[{") and original[int(last) - 1].strip().startswith("}")


def issue(i: int) -> dict:
    api = f"https://api.example.com/issues/{i}"
    return {
        "url": api, "labels_url": f"{api}/labels", "comments_url": f"{api}/comments", "events_url": f"{api}/events",
        "html_url": f"https://example.com/issues/{i}", "id": 7000 + i, "node_id": f"X{i}", "number": i, "title": f"Issue about topic {i}",
        "user": {"login": f"user{i}", "id": i, "avatar_url": f"https://a.example.com/{i}", "url": api, "repos_url": api},
        "labels": [{"id": 1, "name": "bug"}] if i % 2 else [], "state": "open", "milestone": None, "comments": i,
        "body": f"<!-- Please fill in this form. -->\nIt fails when {i} happens. " + "Details follow. " * 60,
    }


def test_a_list_of_issues_keeps_every_issue_and_who_wrote_it():
    text = json.dumps([issue(i) for i in range(1, 31)])
    out, stored = shape(text, tool="mcp", command="mcp__github__list_issues", intent="which issue is about topic 12?")
    assert out.steps == ["structured"] and len(out.text) < 0.25 * len(text)
    assert all(f"Issue about topic {i}" in out.text and f"user{i}" in out.text for i in range(1, 31))
    assert "[comment] It fails when 12 happens" in out.text and "Please fill in" not in out.text
    assert "state=open" in out.text and "avatar_url" in out.text.split("Fields left out: ")[1]
    # A row starts with its line in the stored original.
    row = next(line for line in out.text.split("\n") if "topic 12|" in line)
    assert '"number": 12' in "\n".join(stored.split("\n")[int(row.split("|")[0]) - 1 :][:12])


def test_identifiers_are_never_cut_short():
    rows = [{"id": f"{i:08x}-aaaa-{'d' * 60}", "file": f"src/{i}/{'deep/' * 20}f.py", "note": "long text " * 300} for i in range(20)]
    out, _ = shape(json.dumps(rows), tool="mcp", command="mcp__x__list")
    assert all(row["id"] in out.text and row["file"].removeprefix("src/") in out.text for row in rows)


def test_folds_point_at_the_right_lines():
    paths = {f"/thing{i}": {"get": {"summary": f"Get thing {i}", "responses": {str(c): {"description": "words " * 20} for c in range(200, 206)}}} for i in range(12)}
    paths["/pets/byStatus"] = {"get": {"summary": "Finds pets by status", "operationId": "findPets"}}
    text = json.dumps({"openapi": "3.1", "paths": paths}, indent=2)
    out, stored = shape(text, tool="bash", command="curl -s api/openapi.json", intent="how do I find pets by status")
    assert "operationId: findPets" in out.text
    assert '"summary": "Get thing 7"' in cited(out.text, stored, "/thing7:")


def test_objects_shown_by_name_say_where_the_rest_is():
    via = [{"source": 1, "name": "minimist", "title": f"Prototype Pollution {i}", "url": "u", "severity": "critical"} for i in (1, 2)]
    text = json.dumps({"vulnerabilities": {f"pkg{i}": {"name": f"pkg{i}", "severity": "low", "note": "x" * 300} for i in range(8)} | {
        "minimist": {"name": "minimist", "severity": "critical", "via": via}}}, indent=2)
    out, stored = shape(text, tool="bash", command="npm audit --json", intent="which package is critical")
    assert "Prototype Pollution 1 (severity: critical), Prototype Pollution 2 (severity: critical)" in out.text
    assert '"severity": "critical"' in cited(out.text, stored, "Prototype Pollution 2")


def test_the_column_and_the_rows_that_the_question_names_stay():
    rows = [{"id": i, "num": f"1.{i}.0", "yanked": i in (41, 97), "checksum": f"{i:064x}", "license": "MIT " * 12,
             "features": {"a": ["b"] * 9, "c": ["d"] * 9}, "links": f"/api/v1/{i}"} for i in range(150)]
    out, _ = shape(json.dumps(rows), tool="bash", command="curl crates", intent="which releases were yanked?")
    assert "yanked" in out.text.split("\n")[0]
    assert all(re.search(rf"\b1\.{i}\.0\b.*true", out.text) for i in (41, 97))


def test_a_long_text_shows_its_start_and_the_part_asked_about():
    body = "Released on Monday.\n" + "* Fix a small thing in the parser.\n" * 200 + "## Breaking changes\n* The default is now 3.11.\n" + "* More.\n" * 200
    out, _ = shape(json.dumps([{"tag": f"v{i}", "body": body if i == 3 else "Released.\n" * 200} for i in range(9)]),
                   tool="bash", command="gh api releases", intent="what are the breaking changes?")
    row = next(line for line in out.text.split("\n") if "|v3|" in line)
    assert "Released on Monday." in row and "Breaking changes * The default is now 3.11." in row


def test_a_file_tree_keeps_every_name():
    def folder(name, depth):
        inside = [folder(f"{name}{i}", depth - 1) for i in range(3)] if depth else []
        return {"name": name, "type": "directory", "children": [*inside, *({"name": f"{name}_{i}.rs", "type": "file"} for i in range(6))]}

    text = json.dumps([folder("a", 3), folder("b", 2)], indent=2)
    out, _ = shape(text, tool="mcp", command="mcp__fs__directory_tree")
    assert len(out.text) < 0.3 * len(text)
    assert set(re.findall(r"\w+\.rs", out.text)) == set(re.findall(r"\w+\.rs", text))
    assert "\na/a1/a12/: a12_0.rs" in out.text


def test_a_diffstat_keeps_every_file_or_the_largest():
    def stat(count):
        lines = [f" src/pkg/module_{i:04}.py | {9000 + i if i in (333, 7) else i % 9:>5} {'+' * 9}{'-' * 40}" for i in range(count)]
        return "\n".join([*lines, f" {count} files changed, 900 insertions(+), 12 deletions(-)"])

    out, _ = shape(stat(60), tool="bash", command="git diff --stat HEAD~9")
    assert out.steps == ["listing"] and all(f"module_{i:04}.py|" in out.text for i in range(60))
    out, _ = shape(stat(900), tool="bash", command="git diff --stat HEAD~9")
    assert "module_0333.py|9333" in out.text and "module_0007.py|9007" in out.text and "900 files changed" in out.text


def test_the_package_that_was_asked_for_is_news():
    log = "\n".join(f"Setting up lib{i} (1.{i}) ..." for i in range(60)) + "\nSetting up nginx (1.22.1-9) ...\n" + DOWNLOADS
    out, _ = shape(log, tool="bash", command="apt-get install -y nginx")
    assert "Setting up nginx (1.22.1-9) ..." in out.text and "lib7" not in out.text


def test_a_class_named_in_the_question_shows_its_methods():
    group = "class Group(Command):\n" + '    """Doc."""\n' * 80 + "".join(f"    def method_{i}(self):\n        return {i}\n" for i in range(20))
    source = "".join(f"def other_{i}(x):\n    return x\n\n" for i in range(300)) + group
    out, _ = shape(source, tool="read", path="core.py", intent="how does a Group find a command")
    assert all(f"def method_{i}(self)" in out.text for i in range(20))


def test_a_map_with_many_entries_shows_the_newest():
    versions = {f"1.{i}.0": {"name": "lib", "version": f"1.{i}.0", "dependencies": {"dep": f"^{i}"}, "files": ["x" * 80] * 6} for i in range(200)}
    out, _ = shape(json.dumps({"name": "lib", "versions": versions}), tool="bash", command="curl registry")
    assert "1.199.0:" in out.text and "dep: ^199" in out.text


def test_text_in_an_mcp_envelope_is_read_as_what_it_is():
    source = "\n".join(f"def helper_{i}(value):\n    total = value * {i}\n    return total\n" for i in range(200))
    text = json.dumps({"content": source, "path": "pkg/helpers.py", "sha": "abc"})
    out, stored = shape(text, tool="mcp", command="mcp__github__get_file_contents", intent="what does helper_150 do")
    assert out.steps == ["outline"]
    assert "total = value * 150" in out.text
    number = int(re.search(r"(\d+)\| def helper_150", out.text)[1])
    assert stored.split("\n")[number - 1] == "def helper_150(value):" == source.split("\n")[number - 1]


def test_an_encoded_picture_in_a_text_becomes_one_word():
    data = base64.b64encode(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + random.Random(1).randbytes(60_000)).decode()
    text = json.dumps({"content": [{"type": "image", "data": data, "mimeType": "image/png"}]})
    out, stored = shape(text, tool="mcp", command="mcp__fs__read_media_file")
    assert "[image/png data, 58 KB]" in out.text and len(out.text) < 300
    assert data in stored


SNAPSHOT_ITEM = """\
        - listitem [ref=e{a}]:
          - generic [ref=e{b}]:
            - link "Ticket {i}" [ref=e{c}] [cursor=pointer]:
              - /url: /tickets/{i}
            - generic [ref=e{d}]: opened by user{i}
            - button "Close" [ref=e{e}] [cursor=pointer]:
              - generic [ref=e{f}]: Close"""


def test_a_page_keeps_every_control():
    items = "\n".join(SNAPSHOT_ITEM.format(i=i, **{k: 10 * i + n for n, k in enumerate("abcdef")}) for i in range(1, 80))
    text = f"### Page\n- Page URL: https://example.com\n### Snapshot\n```yaml\n- main [ref=e1]:\n  - generic [ref=e2]:\n    - generic [ref=e3]:\n      - list [ref=e4]:\n{items}\n```"
    out, _ = shape(text, tool="mcp", command="mcp__playwright__browser_snapshot")
    assert out.steps == ["snapshot"] and len(out.text) < 0.5 * len(text)
    for i in range(1, 80):
        row = next(line for line in out.text.split("\n") if f'"Ticket {i}"' in line)
        assert f"[ref=e{10 * i + 2}] /tickets/{i}" in row and f'button "Close" [ref=e{10 * i + 4}]' in row and f"user{i}" in row


def test_what_a_page_repeats_and_what_a_field_holds_can_still_be_seen():
    cards = "\n".join(
        f'- article [ref=e{3 * i}]:\n  - heading "Order {i}" [ref=e{3 * i + 1}]\n  - img "Out of stock until January" [ref=e{3 * i + 2}]' for i in range(1, 30)
    )
    fields = '- spinbutton "Quantity (max 10)" [ref=q0]: "1"\n- link "Item" [ref=q1] [cursor=pointer]:\n  - /url: https://shop.example/' + "p/" * 50 + "?id=42"
    out, _ = shape(f"{fields}\n{cards}", tool="mcp", command="mcp__playwright__browser_snapshot")
    assert out.text.count("Out of stock") == 29
    assert '"Quantity (max 10): 1" [ref=q0]' in out.text and "?id=42" in out.text
    news = "\n".join(
        f'- article [ref=e{i}]:\n  - heading "Deployment to production {"failed" if i % 5 == 4 else "succeeded"}" [ref=h{i}]' for i in range(20)
    )
    out, _ = shape(news + "\n- text: " + "x " * 600, tool="mcp", command="mcp__playwright__browser_snapshot")
    assert out.text.count("production failed") == 4


def test_a_long_page_says_where_the_rest_is():
    items = [f"- listitem [ref=a{i}]:\n  - paragraph [ref=p{i}]: entry {i} {'text ' * 9}\n  - button \"Buy {i}\" [ref=b{i}]" for i in range(900)]
    text = "\n".join(items)
    out, stored = shape(text, tool="mcp", command="mcp__playwright__browser_snapshot", intent="buy entry 500")
    gaps = [(int(a), int(b)) for a, b in re.findall(r"\[lines (\d+)-(\d+) omitted\]", out.text)]
    covered = "\n".join("\n".join(stored.split("\n")[a - 1 : b]) for a, b in gaps) + out.text
    assert "[ref=b500]" in out.text
    assert all(f"[ref=b{i}]" in covered for i in range(900))


def test_json_lines_become_a_table():
    lines = [json.dumps({"ts": f"2026-12-28T10:00:{i:02d}", "level": "info", "msg": f"request {i} served"}) for i in range(100)]
    lines[33] = json.dumps({"ts": "2026-12-28T10:00:33", "level": "error", "msg": "upstream refused", "code": 502})
    out, _ = shape("\n".join(lines), tool="bash", command="cat app.jsonl")
    assert out.steps == ["structured"] and "upstream refused" in out.text and "code" in out.text


# --- Files ----------------------------------------------------------------------


def notebook(cells: int = 30) -> dict:
    out = []
    for i in range(cells):
        source = [f"def step_{i}(x):\n", f"    y = x * {i}\n", *[f"    y += {n}\n" for n in range(12)], "    return y"]
        outputs = [
            {"output_type": "stream", "name": "stdout", "text": [f"epoch {n} loss {n}\n" for n in range(60)]},
            {"output_type": "display_data", "metadata": {}, "data": {"image/png": "iVBORw0KGgo" + "Ab3/" * 3000, "text/plain": ["<Figure>"]}},
        ]
        out.append({"cell_type": "code", "execution_count": i, "metadata": {}, "source": source, "outputs": outputs})
    return {"cells": out, "metadata": {"kernelspec": {"language": "python"}}, "nbformat": 4, "nbformat_minor": 5}


def test_a_notebook_is_shown_as_cells():
    out, stored = shape(json.dumps(notebook(), indent=1), tool="bash", command="cat a.ipynb", intent="what does step_17 do")
    assert out.steps == ["notebook", "blobs"]
    assert "    y = x * 17\n" in out.text and "[image/png, 8 KB]" in out.text and "epoch 59 loss 59" in out.text
    # Every cell is at least on the map, with the number other tools use.
    assert all(f"[cell-{i}] code" in out.text for i in range(30))
    assert "def step_3(x):" in cited(out.text, stored, r"\[cell-3\] code")


def test_a_notebook_keeps_what_comes_with_a_picture():
    book = notebook()
    book["cells"][29]["outputs"] = [
        {"output_type": "display_data", "data": {"image/png": "iVBORw0KGgo" + "Ab3/" * 3000, "text/plain": ["R2=0.93"]}},
        {"output_type": "display_data", "data": {"text/latex": ["$x^2$"]}},
    ]
    out, _ = shape(json.dumps(book, indent=1), tool="bash", command="cat a.ipynb", intent="what does step_29 do")
    assert "R2=0.93" in out.text and "$x^2$" in out.text and "<Figure>" not in out.text


def office(name: str, parts: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for part, xml in parts.items():
            archive.writestr(part, xml)
    return data.getvalue()


WORD = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
SHEET = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def test_office_files_are_opened_for_the_agent(tmp_path):
    (tmp_path / "a.docx").write_bytes(office("a", {"word/document.xml": (
        f"<w:document {WORD}><w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Terms</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>Pay in </w:t></w:r><w:r><w:t>30 days.</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Fee</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>5</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )}))
    opened = open_document(ShapeInput(tool="read", text="", path="a.docx", cwd=str(tmp_path)))
    assert opened.text.split("\n")[1:4] == ["# Terms", "Pay in 30 days.", "| Fee | 5 |"]

    (tmp_path / "b.xlsx").write_bytes(office("b", {
        "xl/workbook.xml": f'<workbook {SHEET}><sheets><sheet name="Costs" sheetId="1"/></sheets></workbook>',
        "xl/sharedStrings.xml": f"<sst {SHEET}><si><t>Item</t></si></sst>",
        "xl/worksheets/sheet1.xml": f'<worksheet {SHEET}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>7</v></c></row></sheetData></worksheet>',
    }))
    opened = open_document(ShapeInput(tool="bash", text="PK\x03\x04junk", command=f"cat {tmp_path / 'b.xlsx'}"))
    assert "## Sheet: Costs (1 rows)\n1| Item |  | 7" in opened.text


SLIDES = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
RELATIONS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'


def test_a_shortened_document_still_says_what_it_is():
    pages = "\n".join(f"## Page {i}\n" + f"Sentence about topic {i}.\n" * 30 for i in range(1, 40))
    out, _ = shape(f"[a.pdf as text: 39 pages. Figures are left out.]\n{pages}", tool="read", path="a.pdf.md", intent="topic 20")
    assert out.steps == ["docs"] and "1| [a.pdf as text: 39 pages. Figures are left out.]" in out.text


def test_slides_come_in_their_order_with_their_own_notes(tmp_path):
    def words(tag, text):
        return f"<p:{tag} {SLIDES}><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:{tag}>"

    (tmp_path / "d.pptx").write_bytes(office("d", {
        "ppt/presentation.xml": f'<p:presentation {SLIDES}><p:sldIdLst><p:sldId id="256" r:id="b"/><p:sldId id="257" r:id="a"/></p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": f'<Relationships {RELATIONS}><Relationship Id="a" Type="x/slide" Target="slides/slide1.xml"/><Relationship Id="b" Type="x/slide" Target="slides/slide2.xml"/></Relationships>',
        "ppt/slides/slide1.xml": words("sld", "Closing"),
        "ppt/slides/slide2.xml": words("sld", "Opening"),
        "ppt/slides/_rels/slide2.xml.rels": f'<Relationships {RELATIONS}><Relationship Id="n" Type="x/notesSlide" Target="../notesSlides/notesSlide1.xml"/></Relationships>',
        "ppt/notesSlides/notesSlide1.xml": words("notes", "Say hello"),
    }))
    text = open_document(ShapeInput(tool="read", text="", path="d.pptx", cwd=str(tmp_path))).text
    assert re.findall(r"Slide \d: \w+|Say hello", text) == ["Slide 1: Opening", "Say hello", "Slide 2: Closing"]


def test_cells_look_as_they_do_in_excel(tmp_path):
    cells = '<c r="A1" s="1"><v>46387</v></c><c r="B1" s="2"><v>0.15</v></c><c r="C1"><f>SUM(A1:B1)</f></c><c r="D1" s="3"><v>46387.5</v></c><c r="E1" s="4"><v>1.5</v></c><c r="F1" s="5"><v>6.6875</v></c><c r="XFD1"><v>9</v></c>'
    (tmp_path / "b.xlsx").write_bytes(office("b", {
        "xl/workbook.xml": f'<workbook {SHEET}><sheets><sheet name="Costs" sheetId="1" state="hidden"/></sheets></workbook>',
        "xl/styles.xml": f'<styleSheet {SHEET}><numFmts><numFmt numFmtId="170" formatCode="yyyy\\-mm\\-dd hh:mm"/><numFmt numFmtId="171" formatCode="[h]:mm"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="9"/><xf numFmtId="170"/><xf numFmtId="46"/><xf numFmtId="171"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'<worksheet {SHEET}><sheetData><row r="1">{cells}</row></sheetData></worksheet>',
    }))
    text = open_document(ShapeInput(tool="read", text="", path="b.xlsx", cwd=str(tmp_path))).text
    assert "Costs (1 rows, hidden)" in text
    assert "1| 2026-12-31 | 15% | =SUM(A1:B1) (not calculated) | 2026-12-31 12:00:00 | 36:00:00 | 160:30:00 | XFD=9" in text


def test_a_document_keeps_forms_and_footnotes(tmp_path):
    def p(text, more=""):
        return f"<w:p><w:r><w:t>{text}</w:t>{more}</w:r></w:p>"

    (tmp_path / "f.docx").write_bytes(office("f", {
        "word/document.xml": f"<w:document {WORD}><w:body>{p('Intro', '<w:footnoteReference w:id=\"2\"/>')}<w:sdt><w:sdtContent>{p('Contract value: 40,000 EUR')}</w:sdtContent></w:sdt><w:p><w:moveFrom><w:r><w:t>Old place</w:t></w:r></w:moveFrom><w:r><w:t>Stays</w:t></w:r></w:p><w:tbl><w:tr><w:tc>{p('outer')}<w:tbl><w:tr><w:tc>{p('inner')}</w:tc></w:tr></w:tbl></w:tc></w:tr></w:tbl></w:body></w:document>",
        "word/footnotes.xml": f'<w:footnotes {WORD}><w:footnote w:id="0" w:type="separator">{p("-")}</w:footnote><w:footnote w:id="2">{p("except in 2027")}</w:footnote></w:footnotes>',
        "word/endnotes.xml": f'<w:endnotes {WORD}><w:endnote w:id="3">{p("see annex")}</w:endnote></w:endnotes>',
        "word/comments.xml": "<c/>", "word/media/image1.png": "",
    }))
    text = open_document(ShapeInput(tool="read", text="", path="f.docx", cwd=str(tmp_path))).text
    assert text.split("\n") == ["[f.docx as text: a document, without its pictures, comments]", "Intro[^2]", "Contract value: 40,000 EUR",
                                "Stays", "| outer inner |", "", "[^2]: except in 2027", "[^e3]: see annex"]


def test_a_document_that_unpacks_to_too_much_is_left_alone(tmp_path):
    big = f"<w:document {WORD}><w:body><w:p><w:r><w:t>{'x' * 45_000_000}</w:t></w:r></w:p></w:body></w:document>"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", big)
    (tmp_path / "a.docx").write_bytes(data.getvalue())
    (tmp_path / "b.docx").write_bytes(office("b", {"word/document.xml": f'<!--{"x" * 3000}--><!DOCTYPE d [<!ENTITY e "boom">]><w:document {WORD}/>'}))
    assert len(data.getvalue()) < 100_000
    assert all(open_document(ShapeInput(tool="read", text="", path=name, cwd=str(tmp_path))) is None for name in ("a.docx", "b.docx"))


@pytest.mark.parametrize(
    "fields",
    [
        {"tool": "bash", "command": "cat notes.bin a.docx", "text": "PK\x03\x04"},
        {"tool": "bash", "command": "head -c 4 a.docx", "text": "PK\x03\x04"},
        {"tool": "bash", "command": "cat missing.bin > a.docx", "text": ""},
        {"tool": "read", "path": "a.docx", "text": "# Terms\nThe harness converted this one itself."},
        {"tool": "read", "path": "a.docx", "text": "", "ranged": True},
        {"tool": "read", "path": "missing.docx", "text": ""},
        {"tool": "read", "path": "broken.docx", "text": ""},
        {"tool": "bash", "command": "ls a.docx", "text": "a.docx"},
        {"tool": "bash", "command": "cat a.docx | wc -c", "text": "PK\x03\x04"},
    ],
)
def test_documents_that_are_left_alone(tmp_path, fields):
    (tmp_path / "a.docx").write_bytes(office("a", {"word/document.xml": f"<w:document {WORD}/>"}))
    (tmp_path / "broken.docx").write_bytes(b"not a zip")
    assert open_document(ShapeInput(cwd=str(tmp_path), **fields)) is None


# --- Pictures -------------------------------------------------------------------


def screenshot(text_size: int) -> str:
    """A page of small text, drawn at a size of ``text_size`` pixels per letter."""
    from PIL import Image, ImageDraw, ImageFont

    picture = Image.new("RGB", (2560, 1440), "white")
    draw = ImageDraw.Draw(picture)
    font = ImageFont.load_default(text_size)
    words = random.Random(2)
    for y in range(20, 1420, int(text_size * 1.6)):
        draw.text((20, y), " ".join(str(words.randrange(10**6)) for _ in range(2560 // (4 * text_size))), "black", font)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def test_only_a_picture_that_stays_readable_shrinks():
    fitted = fit(screenshot(36), "claude-opus-5-6")
    assert (fitted.in_tokens, fitted.out_tokens) == (4784, 1560)
    assert fitted.width / fitted.height == pytest.approx(2560 / 1440, rel=0.01)
    assert fit(screenshot(11), "claude-opus-5-6") is None


def test_pictures_that_cannot_be_judged_stay():
    from PIL import Image

    def encode(picture):
        out = io.BytesIO()
        picture.save(out, "PNG")
        return base64.b64encode(out.getvalue()).decode()

    # On its own, small black text on nothing looks like a black rectangle.
    page = Image.open(io.BytesIO(base64.b64decode(screenshot(11)))).convert("L")
    clear = Image.new("RGBA", page.size, "black")
    clear.putalpha(page.point(lambda level: 255 - level))
    deep = Image.new("I;16", (2560, 1440))
    deep.putdata([20 * (i % 2560) for i in range(2560 * 1440)])
    blank = Image.new("RGB", (2560, 1440), "white")
    assert [fit(encode(picture), "claude-opus-5-6") for picture in (clear, deep, blank)] == [None] * 3


@pytest.mark.parametrize(
    ("model", "high"),
    [
        ("claude-opus-4-7", True), ("claude-sonnet-5", True), ("us.anthropic.claude-opus-5-6-v1:0", True),
        ("claude-haiku-4-5-20251001", False), ("claude-opus-4-20250514", False), ("claude", False),
        ("gpt-6.3-astra", False), ("gemini-3-pro", False), (None, False),
    ],
)
def test_pictures_change_only_for_models_that_bill_them_by_size(model, high):
    assert takes_high_resolution(model) is high


def test_picture_tokens_match_the_published_table():
    assert [tokens(200, 200), tokens(1000, 1000), tokens(1920, 1080), tokens(2000, 1500)] == [64, 1296, 2691, 3888]
