"""Integer cents, and a discount split that never loses one (ADR 0004)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable


def format_brl(cents: int) -> str:
    return f"BRL {cents // 100:,}.{cents % 100:02d}"


def split_discount(prices: list[int], discount: int) -> list[int]:
    """Price paid per unit after an order-level discount, using the largest remainder method.

    Each unit first gets its proportional share rounded down. The cents left over go to the
    units with the largest remainders, ties broken by position, so the result is repeatable
    and always adds up to `sum(prices) - discount`.
    """
    total = sum(prices)
    if not 0 <= discount <= total:
        raise ValueError("discount must be between zero and the total")
    if total == 0:
        return list(prices)
    shares = [price * discount // total for price in prices]
    remainders = [price * discount % total for price in prices]
    left_over = discount - sum(shares)
    for index in sorted(range(len(prices)), key=lambda i: (-remainders[i], i))[:left_over]:
        shares[index] += 1
    return [price - share for price, share in zip(prices, shares, strict=True)]


class OrderMoney:
    """What each unit of an order cost after discounts, and what is left to refund."""

    def __init__(self, items: list[dict], discount_cents: int, shipping_cents: int) -> None:
        skus = [item["sku"] for item in items for _ in range(item["quantity"])]
        prices = [item["unit_price_cents"] for item in items for _ in range(item["quantity"])]
        self.shipping_cents = shipping_cents
        self.paid_by_unit: dict[str, list[int]] = {}
        for sku, paid in zip(skus, split_discount(prices, discount_cents), strict=True):
            self.paid_by_unit.setdefault(sku, []).append(paid)

    @property
    def total_cents(self) -> int:
        return sum(sum(units) for units in self.paid_by_unit.values()) + self.shipping_cents

    def lines_cents(self, lines: Iterable[tuple[str, int]], refunded: Counter[str]) -> int:
        """Cents for these units. Units are consumed in order, after those already refunded."""
        total = 0
        for sku, quantity in lines:
            start = refunded[sku]
            units = self.paid_by_unit[sku][start : start + quantity]
            if len(units) != quantity:
                raise ValueError(f"only {len(units)} units of {sku} left to refund")
            total += sum(units)
        return total
