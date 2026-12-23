"""Provider interface for order-flow data.

The core engine depends on this interface, not on a single vendor. Another
order-flow provider can be added later by implementing OrderFlowProvider.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .client import OrderFlowMCPClient


@runtime_checkable
class OrderFlowProvider(Protocol):
    name: str

    def connect(self) -> bool: ...
    def is_connected(self) -> bool: ...
    def discover_tools(self) -> dict[str, dict]: ...
    def call_tool(self, name: str, arguments: dict | None = None) -> dict: ...
    def check_health(self) -> dict: ...
    def health(self) -> dict: ...
    def close(self) -> None: ...


class MCPOrderFlowProvider:
    """Adapter exposing OrderFlowMCPClient through the provider interface."""

    name = "orderflow_mcp"

    def __init__(self, client: OrderFlowMCPClient) -> None:
        self.client = client

    def connect(self) -> bool:
        return self.client.connect()

    def ensure_connected(self) -> bool:
        return self.client.ensure_connected()

    def is_connected(self) -> bool:
        return self.client.state == "CONNECTED"

    def discover_tools(self) -> dict[str, dict]:
        return self.client.discover_tools()

    def has_tool(self, name: str) -> bool:
        return self.client.has_tool(name)

    def tool_names(self) -> list[str]:
        return self.client.tool_names()

    def call_tool(self, name: str, arguments: dict | None = None, **kw: Any) -> dict:
        return self.client.call_tool(name, arguments or {}, **kw)

    def check_health(self) -> dict:
        return self.client.check_health()

    def health(self) -> dict:
        return self.client.health()

    def close(self) -> None:
        self.client.close()
