"""Runs only where TEST_POSTGRES_DSN points at a disposable database (CI)."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

import seed
from sql_mcp_guard import Policy, Refused, Service
from sql_mcp_guard.database import Postgres, grants

DSN = os.environ.get("TEST_POSTGRES_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_POSTGRES_DSN is not set")


@pytest.fixture
def postgres(policy: Policy) -> Postgres:
    import psycopg

    with psycopg.connect(DSN, autocommit=True) as connection:
        connection.execute("DROP TABLE IF EXISTS clientes, pedidos, salarios")
        connection.execute(seed.SCHEMA)
    return Postgres(DSN, policy)


def test_query_and_masking(postgres: Postgres, policy: Policy) -> None:
    result = Service(postgres, policy).query("SELECT * FROM clientes ORDER BY id")
    assert result.columns == ["id", "nome", "uf", "observacao"]
    assert result.rows[0] == [1, "Ana Exemplo", "PA", "Ligar em [phone]"]


def test_transaction_is_read_only_without_the_guard(postgres: Postgres) -> None:
    import psycopg

    with pytest.raises(Refused, match="database refused") as refusal:
        postgres.run("SELECT lo_create(0)", 1)
    assert isinstance(refusal.value.__cause__, psycopg.errors.ReadOnlySqlTransaction)


def test_timeout(policy: Policy) -> None:
    quick = Postgres(DSN, replace(policy, timeout_seconds=0.1))
    with pytest.raises(Refused, match="too long"):
        quick.run("SELECT pg_sleep(5)", 1)


def test_printed_grants_block_the_hidden_column(
    postgres: Postgres, policy: Policy
) -> None:
    import psycopg

    with psycopg.connect(DSN) as connection:
        connection.execute("CREATE ROLE guard_test")
        connection.execute(grants(postgres.schema(), policy, "guard_test"))
        connection.execute("SET ROLE guard_test")
        assert connection.execute("SELECT nome FROM clientes").fetchone()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT cpf FROM clientes")
        connection.rollback()
