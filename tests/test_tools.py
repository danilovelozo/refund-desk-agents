import asyncio
import json
from datetime import date

from mcp import Client

from refund_desk.mcp_server import build_server
from refund_desk.shop import Shop
from refund_desk.tools import Lookups


def lookups(customer: str = "C-103") -> Lookups:
    return Lookups(Shop.load(), customer, date(2026, 11, 16), lambda order_id: [])


def test_someone_elses_order_reveals_only_that():
    """AC-11"""
    tools = lookups()
    for look_up in (tools.get_order, tools.get_shipment, tools.get_payments):
        assert look_up("Q-1001") == {"found": True, "belongs_to_this_customer": False}


def test_the_list_holds_only_the_customers_orders():
    """AC-11"""
    orders = lookups("C-118").list_orders()["orders"]
    assert [order["order_id"] for order in orders] == ["Q-1018", "Q-1019"]


def test_the_customer_is_not_an_argument():
    """AC-11"""
    for tool in lookups().tools():
        assert "customer" not in json.dumps(tool.definition()["input_schema"])


def test_days_are_counted_by_code():
    shipment = lookups().get_shipment("Q-1003")
    assert shipment["days_since_delivery"] == 2


def test_mcp_offers_the_same_lookups_and_nothing_else():
    """AC-05, AC-11: over a real client session, in memory."""

    async def session():
        async with Client(build_server(lookups())) as client:
            tools = (await client.list_tools()).tools
            answer = await client.call_tool("get_order", {"order_id": "Q-1001"})
            return tools, answer

    tools, answer = asyncio.run(session())
    assert [t.name for t in tools] == [t.name for t in lookups().tools()]
    assert all(t.annotations.read_only_hint for t in tools)
    assert json.loads(answer.content[0].text)["belongs_to_this_customer"] is False
