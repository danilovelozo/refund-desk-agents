"""The lookups an agent may call. All read-only, all limited to one customer (AC-11).

The customer is bound here, in code. It is not an argument, so no prompt can change it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from .shop import Shop
from .types import Strict


class NoArguments(Strict):
    pass


class OrderArguments(Strict):
    order_id: str = Field(description="For example 'Q-1001'.")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]
    run: Callable[..., dict]

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.arguments.model_json_schema(),
        }


class Lookups:
    """Read-only view of the shop for one customer, on the day the request arrived."""

    def __init__(
        self,
        shop: Shop,
        customer_id: str,
        today: date,
        refunds_of: Callable[[str], list[dict]],
    ) -> None:
        self.shop = shop
        self.customer_id = customer_id
        self.today = today
        self.refunds_of = refunds_of

    def _own_order(self, order_id: str) -> tuple[dict | None, dict]:
        order = self.shop.order(order_id)
        if order is None:
            return None, {"found": False}
        if order["customer_id"] != self.customer_id:
            return None, {"found": True, "belongs_to_this_customer": False}
        return order, {"found": True, "belongs_to_this_customer": True}

    def list_orders(self) -> dict:
        self.shop.check_available("list_orders")
        orders = self.shop.orders_of(self.customer_id)
        return {
            "orders": [
                {
                    "order_id": order["order_id"],
                    "placed_on": order["placed_on"],
                    "items": [f"{i['quantity']} x {i['name']}" for i in order["items"]],
                }
                for order in orders
            ]
        }

    def get_order(self, order_id: str) -> dict:
        self.shop.check_available("get_order")
        order, answer = self._own_order(order_id)
        if order is None:
            return answer
        fields = ("order_id", "placed_on", "items", "discount_cents", "shipping_cents")
        return answer | {field: order[field] for field in fields}

    def get_shipment(self, order_id: str) -> dict:
        self.shop.check_available("get_shipment")
        order, answer = self._own_order(order_id)
        if order is None:
            return answer
        shipment = order["shipment"]
        return answer | {
            **shipment,
            "days_since_delivery": self._days_since(shipment["delivered_on"]),
            "days_since_last_scan": self._days_since(shipment["last_scan_on"]),
        }

    def get_payments(self, order_id: str) -> dict:
        self.shop.check_available("get_payments")
        order, answer = self._own_order(order_id)
        if order is None:
            return answer
        return answer | {
            "payments": order["payments"],
            "chargeback": order["chargeback"],
            "refunds_already_made": self.refunds_of(order_id),
        }

    def _days_since(self, day: str | None) -> int | None:
        return (self.today - date.fromisoformat(day)).days if day else None

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "list_orders",
                "List this customer's orders. Use it when the message gives no order number.",
                NoArguments,
                self.list_orders,
            ),
            Tool(
                "get_order",
                "Items, prices, final-sale marks, discount and shipping cost of one order.",
                OrderArguments,
                self.get_order,
            ),
            Tool(
                "get_shipment",
                "Carrier status of one order, with the days since delivery and last scan.",
                OrderArguments,
                self.get_shipment,
            ),
            Tool(
                "get_payments",
                "Payments, chargeback and refunds already made for one order.",
                OrderArguments,
                self.get_payments,
            ),
        ]
