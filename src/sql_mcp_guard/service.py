"""The three operations the MCP tools expose, independent of MCP."""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pii_mask import Style, mask

from sql_mcp_guard.audit import AuditLog, without_literals
from sql_mcp_guard.database import Database
from sql_mcp_guard.guard import Refused, check, visible_schema
from sql_mcp_guard.policy import Policy


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    masked_cells: int


class Service:
    def __init__(
        self, database: Database, policy: Policy, audit: AuditLog | None = None
    ) -> None:
        self._database = database
        self._policy = policy
        self._audit = audit or AuditLog(None)

    def list_tables(self) -> dict[str, str]:
        visible = visible_schema(self._database.schema(), self._policy)
        return {name: self._policy.tables[name.lower()].description for name in visible}

    def describe_table(self, table: str) -> dict[str, str]:
        visible = visible_schema(self._database.schema(), self._policy)
        if table.lower() not in visible:
            # The same words whether the table is hidden or missing.
            raise Refused(f"table {table} is not available")
        return visible[table.lower()]

    def query(self, sql: str) -> QueryResult:
        started = time.perf_counter()
        logged = without_literals(sql, self._database.dialect)
        limit = self._policy.max_rows
        try:
            safe = check(
                sql, self._database.schema(), self._policy, self._database.dialect
            )
            # One extra row is how "there is more" is known without a COUNT.
            columns, rows = self._database.run(safe, limit + 1)
        except Refused as refusal:
            self._audit.write(decision="refused", reason=str(refusal), sql=logged)
            raise

        masked = 0
        output: list[list[Any]] = []
        for row in rows[:limit]:
            cells = []
            for value in row:
                cell, changed = self._clean(value)
                masked += changed
                cells.append(cell)
            output.append(cells)
        self._audit.write(
            decision="allowed",
            sql=logged,
            rows=len(output),
            masked_cells=masked,
            ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return QueryResult(columns, output, len(rows) > limit, masked)

    def _clean(self, value: Any) -> tuple[Any, bool]:
        if value is None or isinstance(value, (bool, float)):
            return value, False
        if isinstance(value, (bytes, memoryview)):
            return f"<{len(value)} bytes>", False
        text = str(value)
        if self._policy.mask_pii:
            probes = [text]
            if isinstance(value, (int, Decimal)) and text.isdigit() and len(text) >= 9:
                # Legacy databases keep CPF in integer or NUMERIC columns, which
                # drop the leading zeros that the check digits depend on.
                probes = [text.zfill(11), text.zfill(14), text]
            for probe in probes:
                masked, vault = mask(probe, style=Style.LABEL)
                if vault.kinds:
                    return self._shorten(masked), True
        return (value if isinstance(value, int) else self._shorten(text)), False

    def _shorten(self, text: str) -> str:
        limit = self._policy.max_cell_chars
        return text if len(text) <= limit else text[:limit] + "…"
