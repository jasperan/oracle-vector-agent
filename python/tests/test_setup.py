"""Setup, launcher, and configuration tests that need no database."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from oracle_vector_agent.oracle import OracleConfig
from oracle_vector_agent.oracle.config import after_hours, excluded_directories
from oracle_vector_agent.setup import change_setting, install_launcher, set_after_hours, write_config

LAUNCHER = Path(__file__).resolve().parents[2] / "plugin" / "bin" / "oracle-vector-agent"


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    for name in list(os.environ):
        if name.startswith("ORACLE_VECTOR_AGENT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path))
    return tmp_path


def test_launcher_survives_repeated_setup(home):
    original = LAUNCHER.read_text()
    first = install_launcher()
    second = install_launcher()
    assert first == second and second.resolve() == LAUNCHER
    assert LAUNCHER.read_text() == original


def test_launcher_runs_through_symlinks(home):
    link = home / "again"
    link.symlink_to(install_launcher())
    result = subprocess.run([str(link), "hook", "nonsense"], capture_output=True, text=True, timeout=20)
    assert "usage: oracle-vector-agent hook" in result.stderr


def test_config_round_trip_is_private(home):
    cfg = OracleConfig("app", "p@ss/word", "localhost:1521/FREEPDB1")
    path = write_config(cfg)
    assert path.stat().st_mode & 0o777 == 0o600
    assert OracleConfig.from_env() == cfg


def test_project_database_variables_are_ignored(home, monkeypatch):
    for name, value in {"USER": "app", "PASSWORD": "x", "DSN": "prod:1521/APP"}.items():
        monkeypatch.setenv(f"ORACLE_{name}", value)
    with pytest.raises(RuntimeError, match="No database configured"):
        OracleConfig.from_env()


def test_dsn_parsing():
    cfg = OracleConfig.from_dsn("app/p@ss@//localhost:1522/FREEPDB1")
    assert (cfg.user, cfg.password, cfg.dsn) == ("app", "p@ss", "localhost:1522/FREEPDB1")
    with pytest.raises(ValueError):
        OracleConfig.from_dsn("not-a-dsn")


def test_settings_survive_a_new_ranker(home, monkeypatch):
    assert set_after_hours(True) == 1 and not after_hours()  # Nothing to change yet.
    cfg = OracleConfig(user="u", password="p", dsn="localhost:1/X")
    path = write_config(cfg)
    assert not after_hours()
    set_after_hours(True)
    change_setting("exclude", [str(home)])
    write_config(OracleConfig(user="u", password="p", dsn="localhost:1/X", reranker_model="OTHER"))
    assert after_hours() and OracleConfig.from_env().reranker_model == "OTHER"
    assert excluded_directories() == [home.resolve()]
    assert path.stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_AFTER_HOURS", "0")
    assert not after_hours()
    monkeypatch.delenv("ORACLE_VECTOR_AGENT_AFTER_HOURS")
    set_after_hours(False)
    assert not after_hours() and OracleConfig.from_env().password == "p"
