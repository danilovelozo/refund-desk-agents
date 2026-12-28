"""The same read-only lookups over MCP, for one customer chosen when the server starts.

Nothing here approves or pays. See docs/adr/0007.

    python -m refund_desk.mcp_server --customer C-101 --db refund-desk.sqlite3
"""

from __future__ import annotations

import argparse
from datetime import date

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .desk import Desk
from .shop import Shop
from .store import Store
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


def open_lookups(customer_id: str, db: str, today: date) -> Lookups:
    shop = Shop.load()

    def refunds_of(order_id: str) -> list[dict]:
        # The server may run a tool in another thread, and a SQLite connection stays in one.
        return Desk(shop, Store(db)).refunds_of(order_id)

    return Lookups(shop, customer_id, today, refunds_of)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customer", required=True)
    parser.add_argument("--db", default="refund-desk.sqlite3", help="the desk's SQLite file")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    build_server(open_lookups(args.customer, args.db, args.today)).run("stdio")


if __name__ == "__main__":
    main()
