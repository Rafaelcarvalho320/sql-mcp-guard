"""One JSON line per question asked, with no personal data in it."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError


def without_literals(sql: str, dialect: str) -> str:
    """`WHERE email = 'ana@x.com'` becomes `WHERE email = ?`.

    Someone looked up by an agent must not end up in the log of lookups. SQL
    that does not parse is not logged at all, since it cannot be cleaned.
    """
    try:
        trees = [tree for tree in parse(sql, dialect=dialect) if tree is not None]
    except SqlglotError:
        return "<unparseable>"
    cleaned = []
    for tree in trees:
        if tree.find(exp.Command):
            cleaned.append("<command>")
            continue
        tree = tree.transform(
            lambda node: exp.Placeholder() if isinstance(node, exp.Literal) else node
        )
        cleaned.append(tree.sql(dialect=dialect, comments=False))
    return "; ".join(cleaned)


class AuditLog:
    def __init__(self, path: str | Path | None) -> None:
        self._path = Path(path) if path else None

    def write(self, **event: object) -> None:
        if self._path is None:
            return
        event = {"at": datetime.now(timezone.utc).isoformat(), **event}
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
