"""`sql-mcp-guard serve` for the MCP client, `check` and `grants` for humans."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from sql_mcp_guard import policy as policies
from sql_mcp_guard.audit import AuditLog
from sql_mcp_guard.database import Database, Postgres, SQLite, grants
from sql_mcp_guard.guard import Refused, check
from sql_mcp_guard.server import build
from sql_mcp_guard.service import Service


def _database(sqlite: str | None, policy: policies.Policy) -> Database:
    if sqlite:
        return SQLite(sqlite, policy)
    # The DSN holds a password, and arguments are visible to every process.
    if dsn := os.environ.get("SQL_MCP_GUARD_DSN"):
        return Postgres(dsn, policy)
    raise SystemExit("pass --sqlite PATH or set SQL_MCP_GUARD_DSN")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sql-mcp-guard", description=__doc__)
    parser.add_argument("--policy", required=True, help="TOML policy file")
    parser.add_argument("--sqlite", help="SQLite file (otherwise SQL_MCP_GUARD_DSN)")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="speak MCP over stdin/stdout")
    serve.add_argument("--audit", help="append one JSON line per query to this file")
    checker = commands.add_parser("check", help="show what one query would become")
    checker.add_argument("sql")
    granter = commands.add_parser("grants", help="print column GRANTs for a role")
    granter.add_argument("role")
    args = parser.parse_args(argv)

    policy = policies.load(args.policy)
    database = _database(args.sqlite, policy)
    if args.command == "serve":
        build(Service(database, policy, AuditLog(args.audit))).run("stdio")
    elif args.command == "check":
        try:
            print(check(args.sql, database.schema(), policy, database.dialect))
        except Refused as refusal:
            print(f"refused: {refusal}", file=sys.stderr)
            return 1
    else:
        print(grants(database.schema(), policy, args.role))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
