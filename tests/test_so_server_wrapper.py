"""Smoke test: verify so_server.py registers the 5 MCP tools via create_mcp_server."""

from __future__ import annotations

import asyncio

import pytest

from so_mcp import so_server


def test_mcp_server_registers_5_tools() -> None:
    """Verify all 5 tools are registered on the mcp server object."""
    tools = asyncio.run(so_server.mcp.list_tools())
    tool_names = sorted(t.name for t in tools)

    expected = sorted(
        [
            "so_dashboard",
            "so_find_by_url",
            "so_inventory_search",
            "so_source_check",
            "so_source_report",
        ]
    )

    assert tool_names == expected, f"Expected {expected}, got {tool_names}"


@pytest.mark.contract
def test_deprecation_hints_point_to_the_right_cli_command() -> None:
    """Ogni tool MCP deprecato indica il comando CLI che lo sostituisce davvero.

    Regressione vista in review: so_source_check e so_dashboard puntavano
    entrambi a `so-source status`.
    """
    expected = {
        "so_source_report": "so-source report",
        "so_dashboard": "so-source dashboard",
        "so_inventory_search": "so-source search",
        "so_source_check": "so-source check",
        "so_find_by_url": "so-source find-url",
    }
    tools = {
        tool.name: (tool.description or "") for tool in asyncio.run(so_server.mcp.list_tools())
    }
    for tool_name, command in expected.items():
        assert command in tools[tool_name], f"{tool_name}: manca '{command}'"


def test_guard_turns_exception_into_error_dict() -> None:
    """guard() from lab_connectors.mcp wraps exceptions as {error, message}."""
    from lab_connectors.mcp import guard

    def raising() -> dict:
        raise ValueError("test error")

    result = guard(raising)
    assert "error" in result
    assert "message" in result
    assert result["error"] == "unexpected_error"
    assert "test error" in result["message"]


def test_guard_timed_logs_and_wraps_exception() -> None:
    """guard_timed() wraps exceptions and includes timing metadata in logs."""
    from lab_connectors.mcp import guard_timed

    def raising() -> dict:
        raise ValueError("test timed error")

    result = guard_timed(raising, "test_tool", logger_name="test-server")
    assert "error" in result
    assert "message" in result
    assert result["error"] == "unexpected_error"
    assert "test timed error" in result["message"]


def test_guard_timed_returns_dict_result() -> None:
    """guard_timed() passes through a successful dict result unchanged."""
    from lab_connectors.mcp import guard_timed

    def working() -> dict:
        return {"result_key": 42, "nested": {"a": 1}}

    result = guard_timed(working, "working_tool", logger_name="test-server")
    assert result == {"result_key": 42, "nested": {"a": 1}}


pytestmark = pytest.mark.smoke
