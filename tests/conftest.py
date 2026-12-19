from __future__ import annotations

from pathlib import Path

import pytest

import seed
from sql_mcp_guard import Policy, Service
from sql_mcp_guard import policy as policies
from sql_mcp_guard.audit import AuditLog
from sql_mcp_guard.database import SQLite

EXAMPLE_POLICY = Path(__file__).parent.parent / "examples" / "policy.toml"


@pytest.fixture
def policy() -> Policy:
    return policies.load(EXAMPLE_POLICY)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    target = tmp_path / "demo.db"
    seed.create(str(target))
    return target


@pytest.fixture
def database(path: Path, policy: Policy) -> SQLite:
    return SQLite(path, policy)


@pytest.fixture
def audit_file(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def service(database: SQLite, policy: Policy, audit_file: Path) -> Service:
    return Service(database, policy, AuditLog(audit_file))
