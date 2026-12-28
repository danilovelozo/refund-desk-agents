import pytest

from refund_desk import guard
from refund_desk.shop import Shop
from refund_desk.types import Claim, Proposal

from .helpers import claim, no_refund, proposal, request


def run(proposal_: dict, claim_: dict | None = None, refunds=None, **request_changes):
    shop = Shop.load()
    p = Proposal(**proposal_)
    if refunds is None:
        refunds = shop.order(p.order_id)["past_refunds"] if shop.order(p.order_id) else []
    checked_claim = Claim(**claim_) if claim_ else None
    return guard.check(p, request(**request_changes), shop, refunds, checked_claim)


def test_a_valid_refund_passes_with_its_amount():
    result = run(proposal(), claim())
    assert result.ok
    assert result.amount_cents == 4500


def refund_of(sku: str, quantity: int = 1, **changes) -> dict:
    return proposal(lines=[{"sku": sku, "quantity": quantity}], **changes)


@pytest.mark.parametrize(
    ("rule", "proposal_", "request_changes"),
    [
        ("P1", proposal(order_id="Q-1001"), {}),
        ("P1", proposal(order_id="Q-9999"), {}),
        (
            "P2",
            refund_of("WAX-KIT", order_id="Q-1013"),
            {"customer_id": "C-113", "received_on": "2026-11-18"},
        ),
        ("P3", proposal(reason="other"), {}),
        ("P4: 31 days", proposal(reason="change_of_mind"), {"received_on": "2026-12-15"}),
        ("P4", proposal(reason="change_of_mind", include_shipping=True), {}),
        (
            "P4: PLAN-WEEK is final sale",
            refund_of("PLAN-WEEK", order_id="Q-1006", reason="change_of_mind"),
            {"customer_id": "C-106"},
        ),
        (
            "P4: not delivered",
            refund_of("SKETCH-A4", order_id="Q-1008", reason="change_of_mind"),
            {"customer_id": "C-108"},
        ),
        ("P5: 15 days", proposal(), {"received_on": "2026-11-29"}),
        ("P5: a photo", refund_of("PEN-HERON", order_id="Q-1005"), {"customer_id": "C-105"}),
        ("P5: shipping", proposal(include_shipping=True), {}),
        ("P5: every unit", refund_of("ORG-BRASS", order_id="Q-1004"), {"customer_id": "C-104"}),
        ("P6: the carrier", proposal(reason="not_received"), {}),
        (
            "P6: refund everything",
            refund_of("WAX-KIT", order_id="Q-1007", reason="not_received"),
            {"customer_id": "C-107"},
        ),
        (
            "P7: only one",
            proposal(
                order_id="Q-1012",
                reason="duplicate_charge",
                lines=[],
                duplicate_payment_id="PAY-1012-2",
            ),
            {"customer_id": "C-112"},
        ),
        (
            "P7: refund the later",
            proposal(
                order_id="Q-1011",
                reason="duplicate_charge",
                lines=[],
                duplicate_payment_id="PAY-1011-1",
            ),
            {"customer_id": "C-111"},
        ),
        (
            "P8: only 0 units",
            refund_of("INK-HARBOR", order_id="Q-1014"),
            {"customer_id": "C-114"},
        ),
        ("P8: only 1 units", refund_of("NB-FIELD", 2), {}),
        ("not in this order", refund_of("WAX-KIT"), {}),
        ("at least one line", proposal(lines=[]), {}),
        (
            "one line only",
            proposal(lines=[{"sku": "NB-FIELD", "quantity": 1}] * 2),
            {},
        ),
        ("typed amount", proposal(reply_to_customer="We refund BRL 45, {amount}."), {}),
        ("must contain {amount}", proposal(reply_to_customer="We refund you."), {}),
        ("only a refund", no_refund("deny", include_shipping=True), {}),
    ],
)
def test_a_broken_rule_is_named(rule, proposal_, request_changes):
    """AC-04"""
    result = run(proposal_, **request_changes)
    assert any(rule in problem for problem in result.violations), result.violations
    assert result.amount_cents == 0


@pytest.mark.parametrize(
    ("day", "ok"), [("2026-11-28", True), ("2026-11-29", False)], ids=["day 14", "day 15"]
)
def test_the_last_day_of_the_window_counts(day, ok):
    assert run(proposal(), received_on=day).ok is ok


def test_the_shipping_is_refunded_once():
    """AC-03"""
    before = [{"lines": [], "shipping": True, "payment_id": None, "amount_cents": 1200}]
    result = run(proposal(include_shipping=True), refunds=before)
    assert "P8: the shipping was already refunded" in result.violations


def test_refunds_never_exceed_what_was_captured():
    """AC-03: even if the history says so little about lines that only the total can tell."""
    before = [{"lines": [], "shipping": False, "payment_id": None, "amount_cents": 9000}]
    result = run(proposal(), refunds=before)
    assert "P8: refunds would exceed what was captured" in result.violations


def test_the_resolver_cannot_change_the_reason_or_the_order():
    """AC-12"""
    result = run(proposal(), claim(reason="change_of_mind", order_id="Q-1001"))
    assert "the reason must be the one in the claim" in result.violations
    assert "the order must be the one in the claim" in result.violations


@pytest.mark.parametrize("flag", ["legal_threat", "safety_or_injury", "order_unclear"])
def test_some_flags_block_any_refund(flag):
    """AC-04"""
    assert not run(proposal(), claim(flags=[flag])).ok


def test_two_people_above_the_limit():
    """AC-07"""
    assert guard.approvals_required(100_000) == 1
    assert guard.approvals_required(100_001) == 2
