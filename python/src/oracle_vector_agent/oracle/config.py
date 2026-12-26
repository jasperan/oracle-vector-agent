"""Oracle configuration and connection helpers."""
from __future__ import annotations

import json
import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oracledb

ENV_PREFIX = "ORACLE_VECTOR_AGENT_"
CONNECT_TIMEOUT_SECONDS = 10
# USD per million input tokens, for agents that do not report their model's
# price. A round number to scale from, not the price of any model.
DEFAULT_INPUT_PRICE = 1.0


def home_dir() -> Path:
    return Path(os.environ.get(f"{ENV_PREFIX}HOME") or Path.home() / ".oracle-vector-agent")


def config_path() -> Path:
    return Path(os.environ.get(f"{ENV_PREFIX}CONFIG") or home_dir() / "config.json")


def parse_price(value: str) -> float:
    """Parse USD per million tokens."""
    price = float(value)
    if not (math.isfinite(price) and price >= 0):
        raise ValueError(f"not a price: {value}")
    return price


def input_price() -> float:
    value = os.environ.get(f"{ENV_PREFIX}INPUT_PRICE")
    return parse_price(value) if value else DEFAULT_INPUT_PRICE


def settings() -> dict[str, Any]:
    """What the config file says besides the connection and the models."""
    path = config_path()
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {key: data[key] for key in ("after_hours", "exclude") if data.get(key)}


def after_hours() -> bool:
    """Whether to describe database activity in the agent's session, for the After Hours viewer."""
    value = os.environ.get(f"{ENV_PREFIX}AFTER_HOURS")
    return value != "0" if value else settings().get("after_hours") is True


def excluded_directories() -> list[Path]:
    """Directories whose tool output is never shaped and never stored."""
    value = os.environ.get(f"{ENV_PREFIX}EXCLUDE")
    return [Path(path).expanduser().resolve() for path in (value.split(os.pathsep) if value else settings().get("exclude", []))]


@dataclass(frozen=True)
class OracleConfig:
    user: str
    password: str
    dsn: str
    reranker_model: str = "TOOL_OUTPUT_RANKER_V2"
    embedder_model: str = "ALL_MINILM_L6_V2"

    def conn_string(self) -> str:
        return f"{self.user}/{self.password}@{self.dsn}"

    @classmethod
    def from_dsn(cls, dsn_string: str, **kwargs: Any) -> OracleConfig:
        """Parse ``user/password@host:port/service`` (also accepts ``@//``)."""
        creds, at, dsn = dsn_string.rpartition("@")
        user, slash, password = creds.partition("/")
        if not (at and slash and user and password and dsn):
            raise ValueError("DSN must look like user/password@host:port/service")
        return cls(user=user, password=password, dsn=dsn.removeprefix("//"), **kwargs)

    @classmethod
    def from_env(cls) -> OracleConfig:
        """Read ``ORACLE_VECTOR_AGENT_*`` variables, then the config file.

        Generic ``ORACLE_*`` variables are ignored on purpose: agents inherit
        the project's shell, and those often point at the user's own database.
        """
        env = {
            name: os.environ.get(f"{ENV_PREFIX}{name}", "")
            for name in ("DSN", "USER", "PASSWORD", "HOST_DSN")
        }
        if env["DSN"]:
            return cls.from_dsn(env["DSN"])
        if env["USER"] and env["PASSWORD"] and env["HOST_DSN"]:
            return cls(user=env["USER"], password=env["PASSWORD"], dsn=env["HOST_DSN"])
        path = config_path()
        if not path.exists():
            raise RuntimeError(
                f"No database configured. Run `oracle-vector-agent up` or `setup`, or set "
                f"{ENV_PREFIX}DSN=user/password@host:port/service. Looked for {path}."
            )
        data = json.loads(path.read_text(encoding="utf-8"))
        models = {key: data[key] for key in ("reranker_model", "embedder_model") if data.get(key)}
        if data.get("dsn"):
            return cls.from_dsn(data["dsn"], **models)
        return cls(user=data["user"], password=data["password"], dsn=data["host_dsn"], **models)

    def connect(self) -> oracledb.Connection:
        return oracledb.connect(
            user=self.user,
            password=self.password,
            dsn=self.dsn,
            tcp_connect_timeout=CONNECT_TIMEOUT_SECONDS,
        )


@contextmanager
def acquire(conn: Any) -> Iterator[oracledb.Connection]:
    """Yield a connection from a Connection or a ConnectionPool."""
    if isinstance(conn, oracledb.ConnectionPool):
        with conn.acquire() as pooled:
            yield pooled
        return
    yield conn


def read_text(value: Any) -> str:
    if value is None:
        return ""
    return value.read() if hasattr(value, "read") else str(value)


def fit_bytes(value: str, limit: int) -> str:
    """Cut text to a column's byte length without splitting a character."""
    if len(value) * 4 <= limit:
        return value
    encoded = value.encode("utf-8", "replace")
    return value if len(encoded) <= limit else encoded[:limit].decode("utf-8", "ignore")
