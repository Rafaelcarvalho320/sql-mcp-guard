"""Talk to the server as a real MCP client does."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from sql_mcp_guard import Service
from sql_mcp_guard.server import build

POLICY = Path(__file__).parent.parent / "examples" / "policy.toml"


def test_tools_are_listed_as_read_only(service: Service) -> None:
    async def scenario() -> None:
        async with Client(build(service)) as client:
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == {"list_tables", "describe_table", "query"}
            assert all(t.annotations and t.annotations.read_only_hint for t in tools)

    asyncio.run(scenario())


def test_refusal_reaches_the_agent_as_a_tool_error(service: Service) -> None:
    async def scenario() -> None:
        async with Client(build(service)) as client:
            result = await client.call_tool("query", {"sql": "DROP TABLE clientes"})
            assert result.is_error
            assert "only SELECT is allowed" in str(result.content)

    asyncio.run(scenario())


def test_the_command_serves_over_stdio(path: Path) -> None:
    async def scenario() -> None:
        command = StdioServerParameters(
            command=sys.executable,
            args=[
                *("-m", "sql_mcp_guard.cli"),
                *("--policy", str(POLICY)),
                *("--sqlite", str(path)),
                "serve",
            ],
        )
        async with Client(command) as client:
            sql = "SELECT uf, count(*) AS n FROM clientes GROUP BY uf ORDER BY n"
            result = await client.call_tool("query", {"sql": sql})
            assert not result.is_error
            assert result.structured_content is not None
            assert result.structured_content["rows"] == [["SP", 1], ["PA", 2]]

    asyncio.run(scenario())
