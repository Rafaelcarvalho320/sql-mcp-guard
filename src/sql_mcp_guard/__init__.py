"""Let an AI agent query a SQL database without trusting the agent."""

from __future__ import annotations

from sql_mcp_guard.guard import Refused, check
from sql_mcp_guard.policy import Policy, TableRule
from sql_mcp_guard.service import QueryResult, Service

__version__ = "0.1.0"
__all__ = ["Policy", "QueryResult", "Refused", "Service", "TableRule", "check"]
