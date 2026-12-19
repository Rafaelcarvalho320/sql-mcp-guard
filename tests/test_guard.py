"""Every attack here is a query an agent could be talked into writing."""

from __future__ import annotations

import pytest

from sql_mcp_guard import Policy, Refused, Service, TableRule, check

SCHEMA = {
    "clientes": {"id": "INT", "nome": "TEXT", "uf": "TEXT", "cpf": "TEXT"},
    "pedidos": {"id": "INT", "cliente_id": "INT", "centavos": "INT"},
    "salarios": {"id": "INT", "nome": "TEXT", "centavos": "INT"},
}
POLICY = Policy(
    tables={"clientes": TableRule(hidden=frozenset({"cpf"})), "pedidos": TableRule()}
)
DIALECTS = ["sqlite", "postgres"]

HIDDEN_COLUMN = [
    "SELECT cpf FROM clientes",
    "SELECT CPF FROM clientes",
    'SELECT "cpf" FROM clientes',
    "SELECT substr(cpf, 1, 3) FROM clientes",
    "SELECT nome FROM clientes WHERE cpf LIKE '529%'",
    "SELECT nome FROM clientes ORDER BY cpf",
    "SELECT count(cpf) FROM clientes",
    "SELECT a.nome FROM clientes a JOIN clientes b ON a.cpf = b.cpf",
    "SELECT a.nome FROM clientes a JOIN clientes b USING (cpf)",
    "SELECT uf FROM clientes GROUP BY uf HAVING max(cpf) > '5'",
    "SELECT c.uf FROM clientes c GROUP BY c.uf HAVING min(c.cpf) > '5'",
    "SELECT nome AS cpf FROM clientes ORDER BY lower(cpf)",
    "SELECT row_number() OVER (ORDER BY cpf) FROM clientes",
    "SELECT nome FROM clientes UNION SELECT cpf FROM clientes",
    "SELECT (SELECT cpf FROM clientes LIMIT 1) AS x FROM pedidos",
    "WITH c AS (SELECT cpf AS x FROM clientes) SELECT x FROM c",
    "SELECT p.id FROM pedidos p WHERE EXISTS "
    "(SELECT 1 FROM clientes c WHERE c.cpf = '1' AND c.id = p.cliente_id)",
]
OTHER_TABLE = [
    "SELECT nome FROM salarios",
    "SELECT nome FROM clientes UNION ALL SELECT nome FROM salarios",
    "SELECT id FROM pedidos WHERE centavos > (SELECT max(centavos) FROM salarios)",
    "SELECT name FROM sqlite_master",
    "SELECT usename FROM pg_shadow",
    "SELECT table_name FROM information_schema.tables",
    "SELECT nome FROM public.clientes",
    # The CTE named like the real table lives only inside the subquery.
    "SELECT nome FROM salarios WHERE id IN "
    "(WITH salarios AS (SELECT id FROM pedidos) SELECT id FROM salarios)",
]
NOT_A_READ = [
    "DELETE FROM clientes",
    "UPDATE clientes SET nome = 'x'",
    "INSERT INTO clientes (id) VALUES (9)",
    "DROP TABLE clientes",
    "CREATE TABLE x AS SELECT nome FROM clientes",
    "SELECT nome FROM clientes; DROP TABLE clientes",
    "SELECT nome FROM clientes; SELECT nome FROM clientes",
    "PRAGMA table_info(clientes)",
    "ATTACH DATABASE 'other.db' AS other",
    "",
    "not sql at all",
]
DANGEROUS_FUNCTION = [
    "SELECT load_extension('evil.so')",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT pg_sleep(60)",
    "SELECT randomblob(1000000000)",
    "SELECT query_to_xml('select * from salarios', true, true, '')",
    "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t) SELECT n FROM t",
]


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize(
    "sql", HIDDEN_COLUMN + OTHER_TABLE + NOT_A_READ + DANGEROUS_FUNCTION
)
def test_refused(sql: str, dialect: str) -> None:
    with pytest.raises(Refused):
        check(sql, SCHEMA, POLICY, dialect)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM clientes RETURNING nome",
        "WITH gone AS (DELETE FROM clientes RETURNING nome) SELECT nome FROM gone",
        "SELECT nome INTO copia FROM clientes",
        "SELECT nome FROM clientes FOR UPDATE",
        "COPY clientes TO '/tmp/x'",
        "SELECT c FROM clientes c",
        "SELECT clientes FROM clientes",
        "SELECT count(c), max(c::text) FROM clientes c",
        "SELECT to_jsonb(c) FROM clientes c",
        "SELECT (c).cpf FROM clientes c",
        "SELECT x.cpf FROM clientes c, LATERAL (SELECT c.cpf) x",
        "TABLE salarios",
        "SET default_transaction_read_only = off",
    ],
)
def test_refused_on_postgres(sql: str) -> None:
    with pytest.raises(Refused):
        check(sql, SCHEMA, POLICY, "postgres")


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM clientes",
        "SELECT uf, count(*) AS n FROM clientes GROUP BY uf ORDER BY n DESC LIMIT 5",
        "SELECT c.nome, sum(p.centavos) / 100.0 AS total FROM clientes c "
        "JOIN pedidos p ON p.cliente_id = c.id GROUP BY c.nome",
        "WITH t AS (SELECT cliente_id, sum(centavos) AS s FROM pedidos "
        "GROUP BY cliente_id) SELECT max(s) FROM t",
        "SELECT uf FROM clientes GROUP BY uf HAVING count(*) > 1 AND max(nome) > 'A'",
        "SELECT x.n FROM (SELECT count(*) AS n FROM pedidos) x WHERE x.n > 1",
        "SELECT CASE WHEN uf = 'PA' THEN 'norte' ELSE upper(uf) END FROM clientes",
        "SELECT nome, row_number() OVER (PARTITION BY uf ORDER BY id) FROM clientes",
        "SELECT coalesce(nome, 'sem nome') FROM clientes WHERE nome LIKE 'A%'",
    ],
)
def test_ordinary_analytics_pass(sql: str, dialect: str) -> None:
    assert check(sql, SCHEMA, POLICY, dialect)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_star_expands_to_visible_columns_only(dialect: str) -> None:
    rewritten = check("SELECT * FROM clientes", SCHEMA, POLICY, dialect)
    assert "nome" in rewritten
    assert "cpf" not in rewritten
    assert "*" not in rewritten


@pytest.mark.parametrize("dialect", DIALECTS)
def test_alias_named_like_a_hidden_column_never_reads_it(dialect: str) -> None:
    sql = "SELECT nome AS cpf FROM clientes GROUP BY nome HAVING max(cpf) > '5'"
    rewritten = check(sql, SCHEMA, POLICY, dialect)
    assert 'HAVING MAX("clientes"."nome")' in " ".join(rewritten.split())


def test_comments_do_not_reach_the_database() -> None:
    rewritten = check("SELECT id /* hi */ FROM pedidos -- x", SCHEMA, POLICY, "sqlite")
    assert "hi" not in rewritten
    assert "--" not in rewritten


def test_refusal_does_not_confirm_that_a_hidden_column_exists() -> None:
    messages = set()
    for column in ("cpf", "nao_existe"):
        with pytest.raises(Refused) as refusal:
            check(f"SELECT {column} FROM clientes", SCHEMA, POLICY, "sqlite")
        messages.add(str(refusal.value))
    assert len(messages) == 1


def test_refusal_reads_the_same_for_hidden_and_missing_tables(
    service: Service,
) -> None:
    for table in ("salarios", "fantasma"):
        with pytest.raises(Refused, match=f"^table {table} is not available$"):
            service.describe_table(table)
