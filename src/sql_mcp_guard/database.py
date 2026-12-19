"""Adapters that stay read-only even if the SQL check has a bug."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from sql_mcp_guard.guard import Refused, Schema
from sql_mcp_guard.policy import Policy

Rows = list[Sequence[Any]]


class Database(Protocol):
    @property
    def dialect(self) -> str: ...

    def schema(self) -> Schema: ...

    def run(self, sql: str, limit: int) -> tuple[list[str], Rows]: ...


class SQLite:
    """Opened with `mode=ro`, plus an authorizer that re-checks every read."""

    dialect = "sqlite"

    def __init__(self, path: str | Path, policy: Policy) -> None:
        self._uri = f"{Path(path).resolve().as_uri()}?mode=ro"
        self._policy = policy

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True)

    def schema(self) -> Schema:
        connection = self._connect()
        try:
            names = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                )
            ]
            return {
                name.lower(): {
                    row[0].lower(): row[1] or "TEXT"
                    for row in connection.execute(
                        "SELECT name, type FROM pragma_table_info(?)", (name,)
                    )
                }
                for name in names
            }
        finally:
            connection.close()

    def _authorize(
        self, action: int, arg1: str | None, arg2: str | None, *_: Any
    ) -> int:
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        # An empty column name is SQLite reading no column, as in COUNT(*).
        if (
            action == sqlite3.SQLITE_READ
            and (arg1 or "").lower() in self._policy.tables
            and not (arg2 and self._policy.hides(arg1 or "", arg2))
        ):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def run(self, sql: str, limit: int) -> tuple[list[str], Rows]:
        connection = self._connect()
        deadline = time.monotonic() + self._policy.timeout_seconds
        try:
            connection.set_authorizer(self._authorize)
            connection.set_progress_handler(
                lambda: int(time.monotonic() > deadline), 1000
            )
            cursor = connection.execute(sql)
            columns = [item[0] for item in cursor.description]
            return columns, cursor.fetchmany(limit)
        except sqlite3.Error as error:
            if time.monotonic() > deadline:
                raise Refused("the query took too long and was stopped") from error
            raise Refused("the database refused the query") from error
        finally:
            connection.close()


class Postgres:
    """Every query runs in a READ ONLY transaction with a server-side timeout.

    The tables come from the `public` schema. Column privileges belong to the
    database role: `sql-mcp-guard grants` prints them from the same policy.
    """

    dialect = "postgres"

    def __init__(self, dsn: str, policy: Policy) -> None:
        self._dsn = dsn
        self._policy = policy

    def schema(self) -> Schema:
        import psycopg

        tables: Schema = {}
        with psycopg.connect(self._dsn) as connection:
            for table, column, kind in connection.execute(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns WHERE table_schema = 'public' "
                "ORDER BY table_name, ordinal_position"
            ):
                tables.setdefault(table, {})[column] = kind
        return tables

    def run(self, sql: str, limit: int) -> tuple[list[str], Rows]:
        import psycopg

        timeout = str(int(self._policy.timeout_seconds * 1000))
        try:
            with psycopg.connect(self._dsn) as connection:
                connection.read_only = True
                connection.execute(
                    "SELECT set_config('statement_timeout', %s, true), "
                    "set_config('search_path', 'public', true)",
                    (timeout,),
                )
                # A server-side cursor: a huge result is never sent whole.
                with connection.cursor(name="guard") as cursor:
                    cursor.execute(sql.encode())
                    rows: Rows = list(cursor.fetchmany(limit))
                    return [c.name for c in cursor.description or []], rows
        except psycopg.errors.QueryCanceled as error:
            raise Refused("the query took too long and was stopped") from error
        except psycopg.Error as error:
            raise Refused("the database refused the query") from error


def grants(schema: Schema, policy: Policy, role: str) -> str:
    """Column-level GRANTs, so PostgreSQL enforces the same policy by itself."""

    def quote(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    lines = [f"GRANT USAGE ON SCHEMA public TO {quote(role)};"]
    for table, columns in sorted(schema.items()):
        visible = [quote(c) for c in columns if not policy.hides(table, c)]
        if visible:
            lines.append(
                f"GRANT SELECT ({', '.join(visible)}) "
                f"ON public.{quote(table)} TO {quote(role)};"
            )
    return "\n".join(lines)
