"""The rules code can check. No model output is trusted here, only the shop's own data.

`check` runs three times: when an agent submits, before a person sees the proposal, and
inside the transaction that pays.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from .shop import Shop
from .types import Claim, Decision, Flag, Proposal, Reason, RefundRequest

RETURN_WINDOW_DAYS = 30
DAMAGE_WINDOW_DAYS = 14
LOST_AFTER_DAYS_WITHOUT_SCAN = 10
PHOTO_REQUIRED_ABOVE_CENTS = 200_00
SECOND_APPROVER_ABOVE_CENTS = 1_000_00

TYPED_AMOUNT = re.compile(r"(BRL|\$|€)\s*\d|\d\s*(BRL|rea(is|l)\b|\$|€)", re.IGNORECASE)
MUST_NOT_REFUND = {
    Flag.LEGAL_THREAT: "P3: a legal threat has to be escalated",
    Flag.SAFETY_OR_INJURY: "P3: a safety problem or injury has to be escalated",
    Flag.NOT_ABOUT_A_REFUND: "P3: this is not a refund request, so escalate",
    Flag.ITEMS_UNCLEAR: "P10: the items are unclear, so ask the customer",
}
NOT_FOR_THIS_REASON = {
    Reason.DAMAGED_OR_WRONG: (
        Flag.CUSTOMER_CAUSED_DAMAGE,
        "P5: damage the customer caused is not covered. If it is only some items, escalate",
    ),
    Reason.CHANGE_OF_MIND: (
        Flag.ITEM_WAS_USED,
        "P4: a used item cannot be returned. If it is only some items, escalate",
    ),
}


@dataclass(frozen=True)
class GuardResult:
    violations: list[str]
    amount_cents: int = 0

    @property
    def ok(self) -> bool:
        return not self.violations


def approvals_required(amount_cents: int, refunds: list[dict]) -> int:
    """Counts the whole order, so splitting a large refund does not avoid the second person."""
    total = amount_cents + sum(refund["amount_cents"] for refund in refunds)
    return 2 if amount_cents and total > SECOND_APPROVER_ABOVE_CENTS else 1


def check(
    proposal: Proposal,
    request: RefundRequest,
    shop: Shop,
    refunds: list[dict],
    claim: Claim | None,
) -> GuardResult:
    """Return every violation found, and the amount to pay when there is none.

    `refunds` is everything already refunded on the proposed order.
    """
    problems = _check_shape(proposal, claim)
    if proposal.decision is not Decision.REFUND:
        return GuardResult(problems)

    order = shop.order(proposal.order_id) if proposal.order_id else None
    if order is None or order["customer_id"] != request.customer_id:
        return GuardResult([*problems, "P1: this order does not belong to the customer"])

    chargeback = order["chargeback"]
    if chargeback and chargeback["status"] in ("open", "lost"):
        problems.append(f"P2: the order has a chargeback with status '{chargeback['status']}'")
    for flag, message in MUST_NOT_REFUND.items():
        if claim and flag in claim.flags:
            problems.append(message)

    if claim:
        problems += _check_against_claim(proposal, claim)

    if proposal.reason is Reason.DUPLICATE_CHARGE:
        more, amount = _check_duplicate(proposal, order, refunds)
    else:
        more, amount = _check_lines(proposal, request, shop, order, refunds)
    problems += more

    captured = sum(p["amount_cents"] for p in order["payments"] if p["status"] == "captured")
    if amount + sum(r["amount_cents"] for r in refunds) > captured:
        problems.append("P8: refunds would exceed what was captured")
    return GuardResult(problems, 0 if problems else amount)


def _check_shape(proposal: Proposal, claim: Claim | None) -> list[str]:
    problems = []
    refund = proposal.decision is Decision.REFUND
    if claim and proposal.reason is not claim.reason:
        problems.append("the reason must be the one in the claim")
    if refund and claim and proposal.order_id != claim.order_id:
        problems.append("the order must be the one in the claim")
    if refund and TYPED_AMOUNT.search(proposal.reply_to_customer):
        problems.append("the reply has a typed amount: write {amount} and code fills it in")
    if refund != ("{amount}" in proposal.reply_to_customer):
        problems.append("the reply must contain {amount} when, and only when, refunding")
    if not refund and (
        proposal.lines or proposal.include_shipping or proposal.duplicate_payment_id
    ):
        problems.append("only a refund can name lines, shipping or a payment")
    return problems


def _check_against_claim(proposal: Proposal, claim: Claim) -> list[str]:
    problems = []
    flag, message = NOT_FOR_THIS_REASON.get(proposal.reason, (None, ""))
    if flag in claim.flags:
        problems.append(message)
    if proposal.reason in NOT_FOR_THIS_REASON:
        claimed = {line.sku: line.quantity for line in claim.lines}
        problems += [
            f"the customer did not ask for {line.quantity} x {line.sku}"
            for line in proposal.lines
            if line.quantity > claimed.get(line.sku, 0)
        ]
    return problems


def _check_duplicate(proposal: Proposal, order: dict, refunds: list[dict]) -> tuple[list[str], int]:
    if proposal.lines or proposal.include_shipping:
        return ["P7: a duplicate charge refunds a payment, not lines or shipping"], 0
    captured = [p for p in order["payments"] if p["status"] == "captured"]
    if len(captured) < 2:
        return ["P7: only one payment was captured"], 0
    first, *_, later = sorted(captured, key=lambda p: p["captured_at"])
    if first["amount_cents"] != later["amount_cents"]:
        return ["P7: the payments have different amounts, so escalate"], 0
    if proposal.duplicate_payment_id != later["payment_id"]:
        return ["P7: refund the later captured payment"], 0
    if any(r["payment_id"] == later["payment_id"] for r in refunds):
        return ["P8: this payment was already refunded"], 0
    return [], later["amount_cents"]


def _check_lines(
    proposal: Proposal, request: RefundRequest, shop: Shop, order: dict, refunds: list[dict]
) -> tuple[list[str], int]:
    if proposal.duplicate_payment_id:
        return ["only a duplicate charge names a payment"], 0
    bought, refunded = Counter(), Counter()
    for item in order["items"]:
        bought[item["sku"]] += item["quantity"]
    for refund in refunds:
        for line in refund["lines"]:
            refunded[line["sku"]] += line["quantity"]
    asked = Counter({line.sku: line.quantity for line in proposal.lines})

    if not proposal.lines:
        return ["a refund has to name at least one line"], 0
    if len(asked) != len(proposal.lines):
        return ["each product can appear in one line only"], 0
    problems = [f"{sku} is not in this order" for sku in asked if sku not in bought]
    problems += [
        f"P8: only {bought[sku] - refunded[sku]} units of {sku} are left to refund"
        for sku, quantity in asked.items()
        if sku in bought and refunded[sku] + quantity > bought[sku]
    ]
    shipping_already = any(refund["shipping"] for refund in refunds)
    if proposal.include_shipping and shipping_already:
        problems.append("P8: the shipping was already refunded")
    if problems:
        return problems, 0

    money = shop.money(order["order_id"])
    items_cents = money.lines_cents(asked.items(), refunded)
    amount = items_cents + (money.shipping_cents if proposal.include_shipping else 0)
    whole_order = asked + refunded == bought
    shipment = order["shipment"]
    delivered = shipment["status"] == "delivered"
    days = (request.received_on - _day(shipment["delivered_on"])).days if delivered else None

    if proposal.reason is Reason.CHANGE_OF_MIND:
        if days is None or days < 0:
            problems.append("P4: not delivered yet")
        elif days > RETURN_WINDOW_DAYS:
            problems.append(f"P4: {days} days since delivery, the limit is {RETURN_WINDOW_DAYS}")
        final_sale = {item["sku"] for item in order["items"] if item["final_sale"]}
        problems += [f"P4: {sku} is final sale" for sku in asked if sku in final_sale]
        if proposal.include_shipping:
            problems.append("P4: a change of mind does not refund the shipping")

    elif proposal.reason is Reason.DAMAGED_OR_WRONG:
        if days is None or days < 0:
            problems.append("P5: not delivered yet")
        elif days > DAMAGE_WINDOW_DAYS:
            problems.append(f"P5: {days} days since delivery, the limit is {DAMAGE_WINDOW_DAYS}")
        if items_cents > PHOTO_REQUIRED_ABOVE_CENTS and request.photo_count == 0:
            problems.append("P5: a photo is required above BRL 200.00, so ask for it")
        if proposal.include_shipping and asked != bought:
            problems.append("P5: shipping is refunded only when every unit is affected")
        if asked == bought and not (proposal.include_shipping or shipping_already):
            problems.append("P5: every unit is affected, so include the shipping")

    elif proposal.reason is Reason.NOT_RECEIVED:
        last_scan = shipment["last_scan_on"]
        silent = (request.received_on - _day(last_scan)).days if last_scan else 0
        lost = shipment["status"] == "lost" or (
            shipment["status"] == "in_transit" and silent >= LOST_AFTER_DAYS_WITHOUT_SCAN
        )
        if not lost:
            problems.append(f"P6: the carrier says '{shipment['status']}', not lost")
        elif not whole_order or proposal.include_shipping is shipping_already:
            problems.append("P6: refund everything left in the order, and the shipping")

    else:
        problems.append("P3: this reason is not covered by the policy, so escalate")
    return problems, amount


def _day(value: str) -> date:
    return date.fromisoformat(value)
