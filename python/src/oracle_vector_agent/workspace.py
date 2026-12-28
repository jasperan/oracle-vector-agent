"""Snapshots of a git working tree, taken without touching the repository.

``git add`` and ``git write-tree`` run against an index and an object store of
our own under ``~/.oracle-vector-agent/snapshots``. The project's index, refs,
and objects are only read, so a snapshot never shows up in ``git status`` or
gets in the way of a git command the agent runs.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .oracle.config import home_dir

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 4
ROOT_TIMEOUT_SECONDS = 1
MAX_UNTRACKED_FILES = 500
MAX_UNTRACKED_BYTES = 256 * 1024
_SECRET_FILE_RE = re.compile(r"(?:^|/)(?:\.env[^/]*|id_[a-z0-9]+|[^/]*\.(?:pem|key|p12|pfx|jks))$", re.IGNORECASE)
# Never run a program the repository or the user configured for their own use.
_CONFIG = [
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-c", "gc.auto=0",
    "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false",
]


@dataclass(frozen=True)
class Workspace:
    """A checkout. ``project`` is shared by all worktrees and clones of a repository.

    Containers often share a path such as ``/app``, so a path alone names
    neither. ``former`` holds the worktree and project names this checkout may
    have been recorded under before.
    """

    root: Path
    worktree: str
    project: str
    index: Path
    objects: Path
    former: tuple[tuple[str, str], ...]

    @property
    def store(self) -> Path:
        return _store(self.worktree)


def _store(worktree: str) -> Path:
    return home_dir() / "snapshots" / hashlib.sha256(worktree.encode()).hexdigest()[:16]


def _home_id() -> str:
    """A random name for this installation, which a container does not share with the next."""
    path = home_dir() / "id"
    try:
        return path.read_text(encoding="ascii")
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Linked into place whole, so that two processes agree on the first one.
    draft = path.with_name(f"id.{uuid.uuid4().hex}")
    draft.write_text(uuid.uuid4().hex, encoding="ascii")
    try:
        os.link(draft, path)
    except FileExistsError:
        pass
    finally:
        draft.unlink()
    return path.read_text(encoding="ascii")


def _git(
    cwd: Path | str, *args: str, env: dict[str, str] | None = None, stdin: bytes | None = None, timeout: float = TIMEOUT_SECONDS
) -> bytes:
    # A harness may itself run inside a git hook, whose variables name another index.
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(
        ["git", *_CONFIG, *args],
        cwd=cwd,
        env={**clean, "GIT_OPTIONAL_LOCKS": "0", **(env or {})},
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        timeout=timeout,
        check=True,
    )
    return result.stdout


_too_long: set[str] = set()


def _first_commit(root: str, common: str) -> str | None:
    """The commit a repository began with, the same in every clone; ``None`` if there is none to tell."""
    if common in _too_long:
        return None
    try:
        return os.fsdecode(_git(root, "rev-list", "--first-parent", "--max-parents=0", "HEAD", timeout=ROOT_TIMEOUT_SECONDS)).strip()
    except subprocess.TimeoutExpired:
        # Millions of commits. Not worth the wait again.
        _too_long.add(common)
    except (OSError, subprocess.SubprocessError):
        pass  # No commit yet.
    return None


def locate(cwd: str | None) -> Workspace | None:
    """Find the repository around ``cwd``; ``None`` outside of one."""
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        found = _git(
            cwd, "rev-parse", "--path-format=absolute",
            "--show-toplevel", "--git-common-dir", "--git-path", "index", "--git-path", "objects", "--is-shallow-repository",
        )
        home = _home_id()
    except (OSError, subprocess.SubprocessError):
        return None
    root, common, index, objects, shallow = os.fsdecode(found).splitlines()
    # A shallow clone begins wherever it was cut.
    first = _first_commit(root, common) if shallow == "false" else None
    here = f"{home}:{common}"
    project = first or here
    # Up to version 0.5.0 the paths were the names.
    former = [(root, common)]
    if first:
        former.insert(0, (f"{here}:{root}", here))
    worktree = f"{first}:{home}:{root}" if first else f"{here}:{root}"
    return Workspace(Path(root), worktree, project, Path(index), Path(objects), tuple(former))


def claim_former_store(workspace: Workspace) -> tuple[str, str] | None:
    """Take over the snapshots this checkout has under a former name, and return that name.

    Only a checkout that has them is known to be the one recorded under it.
    """
    if workspace.store.exists():
        return None
    for name in workspace.former:
        try:
            _store(name[0]).rename(workspace.store)
        except OSError:
            continue
        return name
    return None


def _environment(workspace: Workspace) -> dict[str, str]:
    store = workspace.store
    return {
        "GIT_INDEX_FILE": str(store / "index"),
        "GIT_OBJECT_DIRECTORY": str(store / "objects"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(workspace.objects),
    }


def snapshot(workspace: Workspace) -> str | None:
    """Record the files as they are now; return the id of the tree."""
    store = workspace.store
    try:
        (store / "objects").mkdir(parents=True, exist_ok=True, mode=0o700)
        store.parent.chmod(0o700)
        if not (store / "index").exists() and workspace.index.exists():
            # Its file times spare git from hashing every file once more.
            shutil.copyfile(workspace.index, store / "index")
        env = _environment(workspace)
        _git(workspace.root, "add", "--update", env=env)
        listed = _git(workspace.root, "ls-files", "--others", "--exclude-standard", "-z", env=env)
        new = [name for name in listed.split(b"\0") if name and _worth_keeping(workspace.root, os.fsdecode(name))]
        if new:
            _git(
                workspace.root, "add", "--pathspec-from-file=-", "--pathspec-file-nul",
                env={**env, "GIT_LITERAL_PATHSPECS": "1"}, stdin=b"\0".join(new[:MAX_UNTRACKED_FILES]),
            )
        os.utime(store)
        return os.fsdecode(_git(workspace.root, "write-tree", env=env)).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("no snapshot of %s: %s", workspace.root, exc)
        # A run that was killed leaves its lock behind; the index is only a cache.
        for name in ("index", "index.lock"):
            (store / name).unlink(missing_ok=True)
        return None


def _worth_keeping(root: Path, name: str) -> bool:
    if _SECRET_FILE_RE.search(name):
        return False
    path = root / name
    return path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_UNTRACKED_BYTES


def changed_files(workspace: Workspace, before: str, after: str) -> list[str] | None:
    """Name the files that differ; ``None`` when a snapshot is gone."""
    if before == after:
        return []
    try:
        listed = _git(workspace.root, "diff", "--name-only", "--no-renames", "-z", before, after, env=_environment(workspace))
    except (OSError, subprocess.SubprocessError):
        return None
    return [os.fsdecode(name) for name in listed.split(b"\0") if name]


def diff(workspace: Workspace, before: str, after: str, files: list[str]) -> str:
    """Return the change to ``files`` as a patch, without files that hold secrets."""
    shown = [name for name in files if not _SECRET_FILE_RE.search(name)]
    if not shown:
        return ""
    try:
        patch = _git(
            workspace.root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--unified=1",
            before, after, "--", *shown,
            env={**_environment(workspace), "GIT_LITERAL_PATHSPECS": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return patch.decode("utf-8", errors="replace")


def forget_old(days: float) -> int:
    """Delete the snapshots of worktrees unused for ``days``."""
    folder = home_dir() / "snapshots"
    removed = 0
    for store in folder.iterdir() if folder.exists() else ():
        if store.stat().st_mtime < time.time() - days * 86400:
            shutil.rmtree(store, ignore_errors=True)
            removed += 1
    return removed
