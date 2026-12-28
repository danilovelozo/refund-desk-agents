import random
from collections import Counter

import pytest

from refund_desk.money import OrderMoney, format_brl, split_discount
from refund_desk.shop import Shop
from refund_desk.types import Proposal


def test_a_proposal_has_nowhere_to_put_an_amount():
    """AC-01"""
    assert not [name for name in Proposal.model_fields if "amount" in name or "cents" in name]


def test_known_split():
    """AC-02: worked out by hand. 1000 over 16400 leaves two cents for the largest remainders."""
    assert split_discount([4500, 4500, 4500, 2900], 1000) == [4225, 4226, 4226, 2723]


def test_refunding_everything_returns_what_was_captured():
    """AC-02: a thousand random orders, refunded unit by unit in random order."""
    rng = random.Random(7)
    for _ in range(1000):
        items = [
            {
                "sku": f"S{n}",
                "quantity": rng.randint(1, 4),
                "unit_price_cents": rng.randint(1, 99_999),
            }
            for n in range(rng.randint(1, 5))
        ]
        total = sum(i["quantity"] * i["unit_price_cents"] for i in items)
        money = OrderMoney(items, rng.randint(0, total), shipping_cents=1500)
        units = [i["sku"] for i in items for _ in range(i["quantity"])]
        rng.shuffle(units)
        refunded: Counter[str] = Counter()
        paid_back = 0
        for sku in units:
            paid_back += money.lines_cents([(sku, 1)], refunded)
            refunded[sku] += 1
        assert paid_back + 1500 == money.total_cents


def test_a_discount_cannot_exceed_the_order():
    with pytest.raises(ValueError):
        split_discount([100], 101)


def test_a_free_order_has_nothing_to_split():
    assert split_discount([0, 0], 0) == [0, 0]


def test_format():
    assert format_brl(1_234_505) == "BRL 12,345.05"


def test_the_shop_file_is_consistent():
    """The first payment of every order equals items, minus discount, plus shipping."""
    shop = Shop.load()
    for order_id, order in shop.orders.items():
        assert order["payments"][0]["amount_cents"] == shop.money(order_id).total_cents, order_id
