"""Shared pytest fixtures for Oracle-backed integration tests."""
from __future__ import annotations

import os
import uuid

import pytest

from oracle_vector_agent.oracle.config import OracleConfig
from oracle_vector_agent.oracle.schema import ensure_schema


@pytest.fixture(scope="session")
def oracle_dsn() -> str:
    dsn = os.environ.get("ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN")
    if not dsn:
        pytest.skip("set ORACLE_VECTOR_AGENT_TEST_ORACLE_DSN=user/password@host:port/service to run Oracle tests")
    return dsn


@pytest.fixture(scope="session")
def oracle_config(oracle_dsn: str) -> OracleConfig:
    return OracleConfig.from_dsn(oracle_dsn)


@pytest.fixture(scope="session")
def oracle_conn(oracle_config: OracleConfig):
    conn = oracle_config.connect()
    ensure_schema(conn)
    yield conn
    conn.close()


@pytest.fixture()
def session_id() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"
