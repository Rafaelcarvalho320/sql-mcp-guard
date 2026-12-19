"""What the agent may see, loaded from a TOML file a human reviews."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


class PolicyError(ValueError):
    """The policy file says something this version does not understand."""


@dataclass(frozen=True)
class TableRule:
    description: str = ""
    hidden: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Policy:
    tables: dict[str, TableRule] = field(default_factory=dict)
    max_rows: int = 100
    max_cell_chars: int = 500
    timeout_seconds: float = 5.0
    mask_pii: bool = True

    def hides(self, table: str, column: str) -> bool:
        rule = self.tables.get(table.lower())
        return rule is None or column.lower() in rule.hidden


_LIMITS = {"max_rows", "max_cell_chars", "timeout_seconds", "mask_pii"}
_TABLE_KEYS = {"description", "hidden"}


def _reject_unknown(where: str, found: dict[str, Any], known: set[str]) -> None:
    # A typo such as `hiden = ["cpf"]` must not silently expose the column.
    if extra := set(found) - known:
        raise PolicyError(f"{where}: unknown key(s) {', '.join(sorted(extra))}")


def parse(data: dict[str, Any]) -> Policy:
    _reject_unknown("policy", data, {"limits", "tables"})
    limits = data.get("limits", {})
    _reject_unknown("[limits]", limits, _LIMITS)
    for key in _LIMITS - {"mask_pii"}:
        if key in limits and not limits[key] > 0:
            raise PolicyError(f"[limits]: {key} must be greater than zero")

    tables: dict[str, TableRule] = {}
    for name, rule in data.get("tables", {}).items():
        _reject_unknown(f"[tables.{name}]", rule, _TABLE_KEYS)
        tables[name.lower()] = TableRule(
            description=rule.get("description", ""),
            hidden=frozenset(column.lower() for column in rule.get("hidden", [])),
        )
    if not tables:
        raise PolicyError("the policy allows no table, so there is nothing to serve")
    return Policy(tables=tables, **limits)


def load(path: str | Path) -> Policy:
    with open(path, "rb") as handle:
        return parse(tomllib.load(handle))
