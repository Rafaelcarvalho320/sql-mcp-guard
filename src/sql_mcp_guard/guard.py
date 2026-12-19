"""Decide whether one SQL statement may run, and rewrite it so that it is safe.

The rule everywhere is to fail closed: a construct this module does not
recognise is refused, rather than let through because nobody forbade it.
"""

from __future__ import annotations

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from sql_mcp_guard.policy import Policy

Schema = dict[str, dict[str, str]]


class Refused(Exception):
    """The query will not run. The message is safe to show to the agent."""


# One message for "hidden" and "missing", so a refusal confirms neither.
UNAVAILABLE_COLUMN = "a column does not exist or is not available; call describe_table"

# Functions are an allowlist: `pg_read_file`, `load_extension`, `pg_sleep` and
# whatever the next database version adds all stay out without being named.
_FUNCTIONS = (
    exp.AggFunc,
    exp.Abs,
    exp.And,
    exp.Case,
    exp.Cast,
    exp.Ceil,
    exp.Coalesce,
    exp.Concat,
    exp.CurrentDate,
    exp.CurrentTimestamp,
    exp.Date,
    exp.DenseRank,
    exp.Exists,
    exp.Extract,
    exp.Floor,
    exp.If,
    exp.Lag,
    exp.Lead,
    exp.Length,
    exp.Lower,
    exp.Nullif,
    exp.Or,
    exp.Rank,
    exp.Round,
    exp.RowNumber,
    exp.Substring,
    exp.TimeToStr,
    exp.TimestampTrunc,
    exp.Trim,
    exp.TsOrDsToTimestamp,
    exp.Upper,
)

_FORBIDDEN = (
    exp.DDL,
    exp.DML,
    exp.Command,
    exp.Into,
    exp.Lock,
    exp.Pragma,
    exp.Set,
)


def visible_schema(schema: Schema, policy: Policy) -> Schema:
    """The schema as the agent knows it: no other table, no hidden column."""
    return {
        table: {c: t for c, t in columns.items() if not policy.hides(table, c)}
        for table, columns in schema.items()
        if table.lower() in policy.tables
    }


def _parse_one(sql: str, dialect: str) -> exp.Query:
    try:
        statements = [s for s in parse(sql, dialect=dialect) if s is not None]
    except SqlglotError as error:
        raise Refused("the SQL could not be parsed") from error
    if len(statements) != 1:
        raise Refused("send exactly one statement")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise Refused("only SELECT is allowed")
    return tree


def _check_nodes(tree: exp.Query) -> None:
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN) and not isinstance(node, exp.Query):
            raise Refused(f"{node.key.upper()} is not allowed")
        if isinstance(node, exp.With) and node.recursive:
            raise Refused("recursive queries are not allowed")
        if isinstance(node, exp.Func) and not isinstance(node, _FUNCTIONS):
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            raise Refused(f"function {name.upper()} is not allowed")


def _check_tables(tree: exp.Query, allowed: Schema) -> None:
    """Every table must resolve, through its own scope, to an allowed one.

    Comparing names against the set of CTEs is not enough: a CTE called
    `salaries` inside a subquery would excuse the real `salaries` outside it.
    """
    seen: set[int] = set()
    for scope in traverse_scope(tree):
        for table in scope.tables:
            seen.add(id(table))
            if isinstance(scope.sources.get(table.alias_or_name), Scope):
                continue
            if table.args.get("db") or table.args.get("catalog"):
                raise Refused("name tables without a schema prefix")
            if table.name.lower() not in allowed:
                raise Refused(f"table {table.name} is not available")
    if any(id(table) not in seen for table in tree.find_all(exp.Table)):
        raise Refused("a table reference could not be resolved")


def _columns_of(source: object, allowed: Schema) -> set[str]:
    if isinstance(source, Scope) and isinstance(source.expression, exp.Query):
        return {name.lower() for name in source.expression.named_selects}
    if isinstance(source, exp.Table):
        return set(allowed.get(source.name.lower(), {}))
    return set()


def _is_output_alias(column: exp.Column, query: object) -> bool:
    # `ORDER BY total` names an output column. Only the bare form does: inside
    # an expression, databases look at the table's columns instead.
    return (
        isinstance(query, exp.Query)
        and isinstance(column.parent, exp.Ordered)
        and column.name.lower() in {name.lower() for name in query.named_selects}
    )


def _check_columns(tree: exp.Query, allowed: Schema) -> None:
    """Resolve every column again, without trusting `qualify` to have done it.

    `qualify` skips HAVING: `HAVING max(cpf) > '5'` came back unchanged, and a
    yes/no answer per query is enough to spell out a hidden value.
    """
    seen: set[int] = set()
    for scope in traverse_scope(tree):
        for column in scope.find_all(exp.Column):
            seen.add(id(column))
            owner: Scope | None = scope
            while owner and column.table not in owner.sources:
                owner = owner.parent
            if owner:
                known = _columns_of(owner.sources[column.table], allowed)
                if column.name.lower() in known:
                    continue
            elif not column.table and _is_output_alias(column, scope.expression):
                continue
            raise Refused(UNAVAILABLE_COLUMN)
    if any(id(column) not in seen for column in tree.find_all(exp.Column)):
        raise Refused("a column reference could not be resolved")


def _check_expanded(tree: exp.Query) -> None:
    for star in tree.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            raise Refused("SELECT * could not be expanded; name the columns")
    for whole_row in tree.find_all(exp.TableColumn):
        # PostgreSQL: `SELECT c FROM customers c` returns the entire row.
        raise Refused(f"{whole_row.name} refers to a whole row; name the columns")


def check(sql: str, schema: Schema, policy: Policy, dialect: str) -> str:
    """Return the SQL to execute, or raise `Refused`.

    The result is regenerated from the checked tree, never the original text,
    so the database cannot read something that the parser read differently.
    """
    tree = _parse_one(sql, dialect)
    allowed = visible_schema(schema, policy)
    _check_nodes(tree)
    _check_tables(tree, allowed)
    try:
        # Hidden columns are absent from `allowed`, so any use of one - in the
        # output, a filter, a join or an ORDER BY - fails to resolve, and a
        # star expands to the visible columns only.
        qualified = qualify(
            tree,
            schema=dict(allowed),
            dialect=dialect,
            validate_qualify_columns=True,
            quote_identifiers=True,
        )
    except SqlglotError as error:
        raise Refused(UNAVAILABLE_COLUMN) from error
    _check_nodes(qualified)
    _check_expanded(qualified)
    _check_columns(qualified, allowed)
    return qualified.sql(dialect=dialect, comments=False)
