"""The same read-only lookups over MCP, for one customer chosen when the server starts.

Nothing here approves or pays. See docs/adr/0007.

    python -m refund_desk.mcp_server --customer C-101
"""

from __future__ import annotations

import argparse
from datetime import date

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .shop import Shop
from .tools import Lookups


def build_server(lookups: Lookups) -> MCPServer:
    server = MCPServer("quillfern-orders", instructions="Read-only order data for one customer.")
    for tool in lookups.tools():
        server.add_tool(
            tool.run,
            name=tool.name,
            description=tool.description,
            annotations=ToolAnnotations(read_only_hint=True),
        )
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customer", required=True)
    parser.add_argument("--today", type=date.fromisoformat, default=date(2026, 11, 20))
    args = parser.parse_args()
    shop = Shop.load()
    past = lambda order_id: shop.orders[order_id]["past_refunds"]  # noqa: E731
    build_server(Lookups(shop, args.customer, args.today, past)).run("stdio")


if __name__ == "__main__":
    main()
