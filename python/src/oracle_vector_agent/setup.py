"""Setup, bootstrap, and health checks for Oracle Vector Agent.

The harness plugins are installed from git, while the Python package needs
``uv`` and a small Oracle schema. ``oracle-vector-agent setup`` configures an
existing database; ``oracle-vector-agent up`` starts a local Oracle AI Database
Free container when no database is configured; ``oracle-vector-agent doctor``
proves the configured schema and ONNX models are usable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oracledb

from .oracle.config import OracleConfig, config_path, home_dir, settings
from .oracle.reranker import (
    DEFAULT_EMBEDDER_MODEL,
    DEFAULT_RERANKER_MODEL,
    model_exists,
    model_size_bytes,
)
from .oracle.schema import TABLES, ensure_schema, existing_tables

# Gerald Venzl's build of Oracle AI Database Free, the one vecdb-migration sets up too.
DB_IMAGE = "ghcr.io/gvenzl/oracle-free:23.26.4"
DB_USER = "VECTOR_AGENT"
DB_TABLESPACE = "VECTOR_AGENT_TS"


@dataclass(frozen=True)
class HubRanker:
    """A ranker on Hugging Face, at one commit: a new upload changes nobody's setup."""

    repo: str
    revision: str


RANKER_REPO = "jasperan/tool-output-reranker"
# The model as Oracle loads it, tokenizer included.
RANKER_FILE = "oracle/tool-output-reranker.onnx"
# Oracle model name -> where it comes from: Hugging Face, or a preset of onnx2oracle.
# A retrained ranker gets a new name. Setup skips names the database already has,
# so a changed revision alone would reach no existing user.
MODEL_PRESETS: dict[str, HubRanker | str] = {
    "TOOL_OUTPUT_RANKER_V2": HubRanker(RANKER_REPO, "5931d290baa2534584bcdddab4810a7c8a48778d"),  # v2
    "TOOL_OUTPUT_RANKER": HubRanker(RANKER_REPO, "2e08c2434ccbc43b84f577993f6900577c090fd7"),  # v1.1
    "MS_MARCO_MINILM_L_6_V2": "ms-marco-MiniLM-L-6-v2",
    "MS_MARCO_MINILM_L_12_V2": "ms-marco-MiniLM-L-12-v2",
    "ALL_MINILM_L6_V2": "all-MiniLM-L6-v2",
}


def local_state_path() -> Path:
    return home_dir() / "local-db.json"


def _write_private(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON that holds a password; it is never readable by others."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2) + "\n")
    temporary.replace(path)


def write_config(cfg: OracleConfig) -> Path:
    target = config_path()
    _write_private(
        target,
        {
            "user": cfg.user,
            "password": cfg.password,
            "host_dsn": cfg.dsn,
            "reranker_model": cfg.reranker_model,
            "embedder_model": cfg.embedder_model,
            **settings(),
        },
    )
    return target


def change_setting(key: str, value: Any) -> bool:
    """Save one setting, or remove it when ``value`` is empty."""
    path = config_path()
    if not path.exists():
        print(f"There is no config file. Set ORACLE_VECTOR_AGENT_{key.upper()} instead.", file=sys.stderr)
        return False
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop(key, None)
    _write_private(path, {**data, **({key: value} if value else {})})
    return True


def set_after_hours(on: bool) -> int:
    if not change_setting("after_hours", on):
        return 1
    print(f"Activity records for After Hours are {'on' if on else 'off'} in new sessions.")
    return 0


def cmd_exclude(args: argparse.Namespace) -> int:
    listed = settings().get("exclude", [])
    wanted = [str(Path(path).expanduser().resolve()) for path in args.directory]
    if wanted:
        kept = [path for path in listed if path not in wanted]
        listed = kept if args.remove else [*kept, *wanted]
        if not change_setting("exclude", listed):
            return 1
    print("\n".join(["Never shortened and never stored, in new sessions:", *listed]) if listed else "No directory is excluded.")
    return 0


def install_launcher() -> Path | None:
    """Link ``~/.oracle-vector-agent/bin/oracle-vector-agent`` to this checkout.

    Hook adapters call that path. Returns ``None`` when the package runs from a
    wheel, which ships no launcher.
    """
    source = Path(__file__).resolve().parents[3] / "plugin" / "bin" / "oracle-vector-agent"
    if not source.exists():
        return None
    link = home_dir() / "bin" / "oracle-vector-agent"
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(source)
    return link


def _engine() -> str | None:
    explicit = os.environ.get("ORACLE_VECTOR_AGENT_CONTAINER_ENGINE")
    if explicit:
        return shutil.which(explicit) or explicit
    for name in ("docker", "podman"):
        found = shutil.which(name)
        if not found:
            continue
        try:
            result = subprocess.run([found, "info"], capture_output=True, text=True, timeout=20)
            if result.returncode == 0:
                return found
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def _free_port(start: int = 1521, end: int = 1599) -> int | None:
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    return None


def _container_running(engine: str, name: str) -> bool | None:
    result = subprocess.run(
        [engine, "inspect", "-f", "{{.State.Running}}", name],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip().lower() == "true"


def _engine_command(engine: str, *args: str, env: dict[str, str] | None = None) -> None:
    result = subprocess.run([engine, *args], capture_output=True, text=True, env=env)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"{Path(engine).name} {args[0]} failed: {detail}")


def _wait_for_database(dsn: str, user: str, password: str, timeout: int = 900) -> oracledb.Connection:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            return oracledb.connect(user=user, password=password, dsn=dsn)
        except Exception as exc:  # container still opening the PDB
            last_error = str(exc).splitlines()[0][:180]
            time.sleep(5)
    raise RuntimeError(f"database did not become ready within {timeout}s: {last_error}")


def _generated_password(prefix: str) -> str:
    return prefix + secrets.token_hex(12)


def _checked_password(value: str, name: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{7,29}", value):
        raise ValueError(
            f"{name} must be 8-30 letters/digits/underscores and start with a letter"
        )
    return value


def _create_database_user(system_conn: oracledb.Connection, user: str, password: str) -> None:
    cur = system_conn.cursor()
    tablespace = DB_TABLESPACE
    datafile = "/opt/oracle/oradata/FREE/FREEPDB1/vector_agent_ts01.dbf"
    cur.execute(
        "SELECT COUNT(*) FROM user_tablespaces WHERE tablespace_name = :name",
        name=tablespace,
    )
    if cur.fetchone()[0] == 0:
        cur.execute(
            f"CREATE TABLESPACE {tablespace} DATAFILE '{datafile}' SIZE 512M "
            "AUTOEXTEND ON NEXT 128M MAXSIZE 8G"
        )
    cur.execute("SELECT COUNT(*) FROM dba_users WHERE username = :name", name=user.upper())
    if cur.fetchone()[0] == 0:
        cur.execute(f"CREATE USER {user} IDENTIFIED BY {password} DEFAULT TABLESPACE {tablespace}")
    else:
        cur.execute(f"ALTER USER {user} IDENTIFIED BY {password}")
    for privilege in (
        "CREATE SESSION",
        "CREATE TABLE",
        "CREATE VIEW",
        "CREATE PROCEDURE",
        "CREATE SEQUENCE",
        "CREATE TRIGGER",
        "CREATE MINING MODEL",
        # Oracle Agent Memory: its store is a property graph with cleanup jobs.
        "CREATE PROPERTY GRAPH",
        "CREATE JOB",
    ):
        cur.execute(f"GRANT {privilege} TO {user}")
    try:
        cur.execute(f"GRANT EXECUTE ON SYS.DBMS_VECTOR TO {user}")
    except oracledb.Error as exc:
        if "ORA-01031" not in str(exc) and "ORA-01917" not in str(exc):
            raise
    try:
        cur.execute(f"ALTER USER {user} QUOTA UNLIMITED ON {tablespace}")
    except oracledb.Error as exc:
        if "ORA-00959" not in str(exc):
            raise
    system_conn.commit()


def _onnx2oracle_command(*, export: bool = False) -> list[str]:
    """How to run onnx2oracle. ``export`` adds PyTorch, 3 GB on Linux, for a model without an ONNX file."""
    override = os.environ.get("ORACLE_VECTOR_AGENT_ONNX2ORACLE")
    if override:
        return shlex.split(override)
    installed = shutil.which("onnx2oracle")
    if installed:
        return [installed]
    python_version = os.environ.get("ORACLE_VECTOR_AGENT_ONNX_PYTHON", "3.12")
    return [
        "uvx",
        "--python",
        python_version,
        *(["--with", "torch==2.6.0"] if export else []),
        "--from",
        "git+https://github.com/jasperan/onnx2oracle",
        "onnx2oracle",
    ]


def _load_published_ranker(model: str, cfg: OracleConfig, ranker: HubRanker) -> None:
    """Load a ranker that is published as an ONNX file, without converting anything."""
    from huggingface_hub import hf_hub_download

    path = hf_hub_download(ranker.repo, RANKER_FILE, revision=ranker.revision)
    metadata = {
        "function": "regression",
        "regressionOutput": "logits",
        "input": {"pre_text_1": ["DATA1"], "pre_text_2": ["DATA2"]},
    }
    conn = cfg.connect()
    try:
        data = conn.createlob(oracledb.DB_TYPE_BLOB)
        data.write(Path(path).read_bytes())
        conn.cursor().execute(
            "BEGIN DBMS_VECTOR.LOAD_ONNX_MODEL("
            "model_name => :name, model_data => :data, metadata => JSON(:metadata)); END;",
            name=model, data=data, metadata=json.dumps(metadata),
        )
    finally:
        conn.close()


def _onnx2oracle_load(model: str, cfg: OracleConfig, *source: str, **env: str) -> int:
    # The connect string travels by environment: arguments are visible in `ps`.
    return subprocess.run(
        [*_onnx2oracle_command(export="--from-huggingface" in source), "load", "--name", model, *source],
        env={**os.environ, "ORACLE_DSN": cfg.conn_string(), **env},
    ).returncode


def load_cached_ranker(model: str, cfg: OracleConfig, repo: str, cache: str) -> int:
    """Load a ranker from a Hugging Face cache folder into Oracle."""
    # Offline, so that it loads what is in the folder and not the newest upload.
    return _onnx2oracle_load(
        model, cfg, "--from-huggingface", repo, "--task", "reranker", "--cache-dir", cache, HF_HUB_OFFLINE="1"
    )


def _load_model(model: str, cfg: OracleConfig) -> int:
    source = MODEL_PRESETS[model]
    if isinstance(source, str):
        return _onnx2oracle_load(model, cfg, source)
    _load_published_ranker(model, cfg, source)
    return 0


def load_missing_models(conn: Any, cfg: OracleConfig) -> int:
    """Load the configured ONNX models that the schema does not have yet."""
    missing = [m for m in (cfg.embedder_model, cfg.reranker_model) if not model_exists(conn, m)]
    unknown = [m for m in missing if m not in MODEL_PRESETS]
    if unknown:
        print(f"No preset for {', '.join(unknown)}; load it with onnx2oracle.", file=sys.stderr)
        return 1
    for model in missing:
        source = MODEL_PRESETS[model]
        origin = source if isinstance(source, str) else source.repo
        wait = "; the first export can take several minutes" if isinstance(source, str) else ""
        print(f"Loading in-database ONNX model {model} ({origin}){wait} ...")
        code = _load_model(model, cfg)
        if code != 0:
            return code
        if not model_exists(conn, model):
            print(f"Model {model} is still missing after the load.", file=sys.stderr)
            return 1
    return 0


def _config_from_args(args: argparse.Namespace) -> OracleConfig:
    models = {
        "reranker_model": args.reranker_model or DEFAULT_RERANKER_MODEL,
        "embedder_model": args.embedder_model or DEFAULT_EMBEDDER_MODEL,
    }
    if args.dsn:
        return OracleConfig.from_dsn(args.dsn, **models)
    password = os.environ.get("ORACLE_VECTOR_AGENT_PASSWORD")
    if not (args.user and args.host_dsn and password):
        raise RuntimeError(
            "pass --user and --host-dsn with ORACLE_VECTOR_AGENT_PASSWORD set, "
            "or --dsn user/password@host:port/service"
        )
    return OracleConfig(user=args.user, password=password, dsn=args.host_dsn.removeprefix("//"), **models)


def _doctor_report() -> int:
    report: dict[str, Any] = {"home": str(home_dir()), "config": str(config_path())}
    try:
        cfg = OracleConfig.from_env()
        report["database"] = f"{cfg.user}@{cfg.dsn}"
        conn = cfg.connect()
        try:
            tables = existing_tables(conn)
            report["version"] = conn.version
            report["tables"] = tables
            report["models"] = {
                model: {
                    "registered": model_exists(conn, model),
                    "bytes": model_size_bytes(conn, model),
                }
                for model in (cfg.embedder_model, cfg.reranker_model)
            }
            ready = len(tables) == len(TABLES) and all(
                item["registered"] for item in report["models"].values()
            )
            report["ready"] = ready
            print(json.dumps(report, indent=2))
            return 0 if ready else 1
        finally:
            conn.close()
    except Exception as exc:
        report["ready"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(report, indent=2))
        return 1


def cmd_setup(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    conn = cfg.connect()
    missing = [m for m in (cfg.embedder_model, cfg.reranker_model) if not model_exists(conn, m)]
    if missing and not args.load_models:
        conn.close()
        print(f"Missing ONNX models: {', '.join(missing)}. Rerun with --load-models.", file=sys.stderr)
        return 1
    print(f"Wrote {write_config(cfg)} (mode 600)")
    return _prepare(conn, cfg)


def cmd_doctor(args: argparse.Namespace) -> int:
    return _doctor_report()


def _configured() -> bool:
    return config_path().exists() or bool(os.environ.get("ORACLE_VECTOR_AGENT_DSN"))


def _start_container(engine: str, container: str) -> tuple[int, str]:
    """Create or start the local database; return its port and SYSTEM password."""
    state_file = local_state_path()
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    running = _container_running(engine, container)
    if running is None:
        port = _free_port()
        if port is None:
            raise RuntimeError("no free local port between 1521 and 1599")
        password = _generated_password("Sys")
        _write_private(state_file, {"container": container, "port": port, "system_password": password})
        image = os.environ.get("ORACLE_VECTOR_AGENT_DB_IMAGE", DB_IMAGE)
        print(f"Starting Oracle AI Database Free container {container} on 127.0.0.1:{port} ...")
        # `-e NAME` without a value copies it from the environment, not argv.
        # Oracle's own image, which an earlier version used, reads ORACLE_PWD.
        _engine_command(
            engine, "run", "-d", "--name", container, "-p", f"127.0.0.1:{port}:1521",
            "-e", "ORACLE_PASSWORD", "-e", "ORACLE_PWD", image,
            env={**os.environ, "ORACLE_PASSWORD": password, "ORACLE_PWD": password},
        )
        return port, password
    if state.get("container") != container:
        raise RuntimeError(
            f"container {container} exists, but {state_file} does not hold its password; "
            "remove the container or set ORACLE_VECTOR_AGENT_CONTAINER to another name"
        )
    if not running:
        print(f"Starting existing container {container} ...")
        _engine_command(engine, "start", container)
    return int(state["port"]), str(state["system_password"])


def cmd_up(args: argparse.Namespace) -> int:
    if _configured():
        # Prepare the configured database; never start a second one beside it.
        cfg = OracleConfig.from_env()
        try:
            conn = cfg.connect()
        except oracledb.Error as exc:
            print(
                f"The configured database {cfg.user}@{cfg.dsn} is not reachable: {exc}\n"
                f"Fix {config_path()} (or ORACLE_VECTOR_AGENT_DSN), or remove it to start a local container.",
                file=sys.stderr,
            )
            return 1
        return _prepare(conn, cfg)

    engine = _engine()
    if not engine:
        print("Neither Docker nor Podman is running. Start one, then rerun this command.", file=sys.stderr)
        return 1
    port, system_password = _start_container(
        engine, os.environ.get("ORACLE_VECTOR_AGENT_CONTAINER", "oracle-vector-agent-db")
    )
    dsn = f"localhost:{port}/FREEPDB1"
    print(f"Waiting for Oracle AI Database Free at {dsn} (up to {args.wait_timeout}s) ...")
    system_conn = _wait_for_database(dsn, "system", system_password, timeout=args.wait_timeout)
    password = _checked_password(
        os.environ.get("ORACLE_VECTOR_AGENT_PASSWORD") or _generated_password("Va"),
        "ORACLE_VECTOR_AGENT_PASSWORD",
    )
    try:
        _create_database_user(system_conn, DB_USER, password)
    finally:
        system_conn.close()
    cfg = OracleConfig(
        user=DB_USER,
        password=password,
        dsn=dsn,
        reranker_model=args.reranker_model or DEFAULT_RERANKER_MODEL,
        embedder_model=args.embedder_model or DEFAULT_EMBEDDER_MODEL,
    )
    # Saved before the slow model load, so a failed load can be resumed.
    print(f"Wrote {write_config(cfg)} (mode 600)")
    return _prepare(cfg.connect(), cfg)


def _prepare(conn: oracledb.Connection, cfg: OracleConfig) -> int:
    try:
        ensure_schema(conn)
        code = load_missing_models(conn, cfg)
    finally:
        conn.close()
    if code != 0:
        return code
    launcher = install_launcher()
    if launcher:
        print(f"Launcher: {launcher}")
    return _doctor_report()
