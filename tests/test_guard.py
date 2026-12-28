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


@pytest.mark.parametrize(
    "flag",
    [
        "legal_threat",
        "safety_or_injury",
        "items_unclear",
        "not_about_a_refund",
        "customer_caused_damage",
    ],
)
def test_some_flags_block_any_refund(flag):
    """AC-04"""
    assert not run(proposal(), claim(flags=[flag])).ok


def test_two_people_above_the_limit():
    """AC-07"""
    assert guard.approvals_required(100_000, []) == 1
    assert guard.approvals_required(100_001, []) == 2


def test_splitting_a_large_refund_does_not_avoid_the_second_person():
    """AC-07"""
    assert guard.approvals_required(30_000, [{"amount_cents": 80_000}]) == 2


def test_only_what_the_customer_asked_for():
    """AC-12: the case and the erasers arrived in one piece."""
    everything = [{"sku": s, "quantity": 1} for s in ("CASE-FELT", "ERASER-SET", "NB-FIELD")]
    result = run(proposal(lines=everything, include_shipping=True), claim())
    assert "the customer did not ask for 1 x CASE-FELT" in result.violations


def test_a_used_item_cannot_be_returned():
    """AC-04"""
    returned = {"reason": "change_of_mind"}
    assert run(proposal(**returned), claim(**returned)).ok
    assert not run(proposal(**returned), claim(**returned, flags=["item_was_used"])).ok


@pytest.mark.parametrize(("status", "ok"), [("open", False), ("lost", False), ("won", True)])
def test_what_each_chargeback_status_means(status, ok):
    """AC-04"""
    shop = Shop.load()
    shop.order("Q-1003")["chargeback"] = {"status": status, "opened_on": "2026-11-15"}
    result = guard.check(Proposal(**proposal()), request(), shop, [], None)
    assert result.ok is ok


DUPLICATE = proposal(
    order_id="Q-1011",
    reason="duplicate_charge",
    lines=[],
    duplicate_payment_id="PAY-1011-2",
)


def test_a_duplicate_payment_is_refunded_once():
    """AC-03"""
    assert run(DUPLICATE, customer_id="C-111").amount_cents == 9700
    before = [{"lines": [], "shipping": False, "payment_id": "PAY-1011-2", "amount_cents": 9700}]
    again = run(DUPLICATE, refunds=before, customer_id="C-111")
    assert again.violations == ["P8: this payment was already refunded"]


def test_payments_of_different_amounts_are_not_duplicates():
    """AC-04"""
    shop = Shop.load()
    shop.order("Q-1011")["payments"][1]["amount_cents"] = 5000
    result = guard.check(Proposal(**DUPLICATE), request(customer_id="C-111"), shop, [], None)
    assert not result.ok


SILENT = refund_of("SKETCH-A4", 2, order_id="Q-1009", reason="not_received", include_shipping=True)


@pytest.mark.parametrize(("day", "ok"), [("2026-11-15", False), ("2026-11-16", True)])
def test_a_parcel_is_lost_after_ten_silent_days(day, ok):
    """AC-04: the last scan was on 2026-11-06."""
    assert run(SILENT, customer_id="C-109", received_on=day).ok is ok


def test_a_lost_parcel_gets_the_shipping_back():
    """AC-04"""
    without = SILENT | {"include_shipping": False}
    assert not run(without, customer_id="C-109", received_on="2026-11-18").ok


def test_a_lost_parcel_may_have_no_scan_at_all():
    shop = Shop.load()
    order = shop.order("Q-1009")
    order["shipment"] = {"status": "lost", "delivered_on": None, "last_scan_on": None}
    assert guard.check(Proposal(**SILENT), request(customer_id="C-109"), shop, [], None).ok


@pytest.mark.parametrize(("price", "ok"), [(200_00, True), (200_01, False)])
def test_the_photo_limit(price, ok):
    """AC-04"""
    shop = Shop.load()
    order = shop.order("Q-1003")
    order["items"][2]["unit_price_cents"] = price
    order["payments"][0]["amount_cents"] = shop.money("Q-1003").total_cents
    assert guard.check(Proposal(**proposal()), request(), shop, [], None).ok is ok


def test_all_damaged_when_the_shipping_was_already_refunded():
    before = [{"lines": [], "shipping": True, "payment_id": None, "amount_cents": 2200}]
    p = refund_of("ORG-BRASS", order_id="Q-1004")
    assert (
        run(p, refunds=before, customer_id="C-104", received_on="2026-11-19").amount_cents == 18900
    )


def test_a_request_dated_before_the_delivery():
    """AC-04"""
    assert not run(proposal(), received_on="2026-11-13").ok


def test_the_same_product_on_two_order_lines():
    """AC-03"""
    shop = Shop.load()
    order = shop.order("Q-1003")
    order["items"].append(dict(order["items"][2]))
    order["payments"][0]["amount_cents"] = shop.money("Q-1003").total_cents
    two = Proposal(**refund_of("NB-FIELD", 2))
    assert guard.check(two, request(), shop, [], None).amount_cents == 9000


@pytest.mark.parametrize(
    "reply", ["BRL 45, {amount}", "45 BRL, {amount}", "90 reais ({amount})", "$900 {amount}"]
)
def test_an_amount_typed_next_to_the_placeholder(reply):
    """AC-01"""
    assert not run(proposal(reply_to_customer=reply)).ok


def test_a_reply_that_does_not_refund_may_quote_the_policy():
    reply = "Items above BRL 200.00 need a photo. Please send one by 27.11.2026."
    assert run(no_refund("ask_customer", reply_to_customer=reply)).ok


@pytest.mark.parametrize(
    ("proposal_", "says"),
    [
        (DUPLICATE | {"include_shipping": True}, "refunds a payment, not lines"),
        (proposal(duplicate_payment_id="PAY-1003-1"), "only a duplicate charge names a payment"),
        (no_refund("deny", duplicate_payment_id="PAY-1003-1"), "only a refund can name"),
        (no_refund("deny", reply_to_customer="No {amount} for you."), "only when, refunding"),
    ],
)
def test_a_proposal_that_mixes_two_answers(proposal_, says):
    """AC-04"""
    customer = "C-111" if proposal_["order_id"] == "Q-1011" else "C-103"
    assert says in str(run(proposal_, customer_id=customer).violations)


def test_a_lost_parcel_after_a_partial_refund():
    """AC-03: only what is left, and the shipping."""
    before = [
        {
            "lines": [{"sku": "SKETCH-A4", "quantity": 1}],
            "shipping": False,
            "payment_id": None,
            "amount_cents": 6200,
        }
    ]
    lines = [{"sku": "SKETCH-A4", "quantity": 1}]
    changes = {"customer_id": "C-109", "received_on": "2026-11-18"}
    assert run(SILENT | {"lines": lines}, refunds=before, **changes).amount_cents == 7700
