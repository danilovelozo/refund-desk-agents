"""The fictional shop: orders, shipments and payments in a JSON file.

In a real system these would be three services. `break_tool` lets tests and evals make one of
them fail on purpose.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .money import OrderMoney

DEFAULT_DATA = Path(__file__).parent / "data" / "shop.json"


class ServiceUnavailable(Exception):
    """A lookup failed. The agent sees it as a tool error."""


class Shop:
    def __init__(self, data: dict) -> None:
        self.orders: dict[str, dict] = {order["order_id"]: order for order in data["orders"]}
        self._failures: Counter[str] = Counter()

    @classmethod
    def load(cls, path: Path = DEFAULT_DATA) -> Shop:
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def order(self, order_id: str) -> dict | None:
        return self.orders.get(order_id)

    def orders_of(self, customer_id: str) -> list[dict]:
        return [o for o in self.orders.values() if o["customer_id"] == customer_id]

    def money(self, order_id: str) -> OrderMoney:
        order = self.orders[order_id]
        return OrderMoney(order["items"], order["discount_cents"], order["shipping_cents"])

    def break_tool(self, name: str, times: int) -> None:
        self._failures[name] = times

    def check_available(self, name: str) -> None:
        if self._failures[name] > 0:
            self._failures[name] -= 1
            raise ServiceUnavailable(f"{name} is temporarily unavailable")
