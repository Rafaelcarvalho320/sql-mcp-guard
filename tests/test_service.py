from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from sql_mcp_guard import Policy, Refused, Service
from sql_mcp_guard.database import SQLite, grants
from sql_mcp_guard.policy import PolicyError, parse


def test_personal_data_in_free_text_is_masked(service: Service) -> None:
    result = service.query("SELECT observacao FROM clientes ORDER BY id")
    assert result.rows == [["Ligar em [phone]"], ["CPF do pai: [cpf]"], [None]]
    assert result.masked_cells == 2


def test_cpf_stored_as_an_integer_is_masked(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    # 012.345.678-90 is a valid CPF, and an integer column drops its first zero.
    connection.executescript(
        "CREATE TABLE t (doc INTEGER, n INTEGER); INSERT INTO t VALUES (1234567890, 7)"
    )
    connection.close()
    policy = parse({"tables": {"t": {}}})
    result = Service(SQLite(path, policy), policy).query("SELECT doc, n FROM t")
    assert result.rows == [["[cpf]", 7]]


def test_cpf_in_a_numeric_column_is_masked(service: Service) -> None:
    # PostgreSQL gives NUMERIC back as Decimal, which also drops the first zero.
    assert service._clean(Decimal("1234567890")) == ("[cpf]", True)
    assert service._clean(Decimal("19.90")) == ("19.90", False)


def test_truncation_is_reported(database: SQLite, policy: Policy) -> None:
    small = Service(database, replace(policy, max_rows=2)).query(
        "SELECT id FROM pedidos"
    )
    assert small.truncated
    assert len(small.rows) == 2
    exact = Service(database, replace(policy, max_rows=4))
    assert not exact.query("SELECT id FROM pedidos").truncated


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT cpf FROM clientes",
        "SELECT nome FROM clientes WHERE cpf = '1'",
        "SELECT nome FROM salarios",
        "SELECT name FROM sqlite_master",
        "DELETE FROM clientes",
        "ATTACH DATABASE ':memory:' AS x",
    ],
)
def test_sqlite_refuses_even_when_the_guard_is_bypassed(
    database: SQLite, sql: str
) -> None:
    """The second layer, called directly with SQL the first would refuse."""
    with pytest.raises(Refused, match="database refused"):
        database.run(sql, 10)


def test_slow_query_is_stopped(path: Path, policy: Policy) -> None:
    database = SQLite(path, replace(policy, timeout_seconds=0.05))
    joins = ", ".join(f"pedidos p{i}" for i in range(20))
    with pytest.raises(Refused, match="too long"):
        database.run(f"SELECT count(*) FROM {joins}", 1)


def test_audit_records_the_question_and_not_the_person(
    service: Service, audit_file: Path
) -> None:
    service.query("SELECT id FROM clientes WHERE nome = 'Ana Exemplo'")
    with pytest.raises(Refused):
        service.query("SELECT cpf FROM clientes WHERE cpf = '529.982.247-25'")
    with pytest.raises(Refused):
        service.query("SELECT 'Ana Exemplo' FROM (((")
    text = audit_file.read_text(encoding="utf-8")
    allowed, refused, broken = [json.loads(line) for line in text.splitlines()]
    assert allowed["decision"] == "allowed"
    assert allowed["rows"] == 1
    assert refused["decision"] == "refused"
    assert broken["sql"] == "<unparseable>"
    assert "Ana" not in text
    assert "529" not in text


def test_a_typo_in_the_policy_is_an_error() -> None:
    with pytest.raises(PolicyError, match="hiden"):
        parse({"tables": {"clientes": {"hiden": ["cpf"]}}})
    with pytest.raises(PolicyError, match="no table"):
        parse({})
    with pytest.raises(PolicyError, match="max_rows"):
        parse({"limits": {"max_rows": 0}, "tables": {"t": {}}})


def test_grants_leave_out_what_the_policy_hides(
    database: SQLite, policy: Policy
) -> None:
    sql = grants(database.schema(), policy, "agente")
    assert 'ON public."clientes" TO "agente"' in sql
    assert "cpf" not in sql
    assert "salarios" not in sql
