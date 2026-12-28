"""Builders shared by the tests."""

from __future__ import annotations

from refund_desk.desk import Desk
from refund_desk.model import ScriptedModel
from refund_desk.shop import Shop
from refund_desk.store import Store
from refund_desk.types import Claim, Proposal, RefundRequest

APPROVE = [("submit", {"verdict": "approve", "findings": []})]


def request(**changes) -> RefundRequest:
    """By default: a torn notebook in order Q-1003, reported two days after delivery."""
    fields = {
        "request_id": "R-1",
        "customer_id": "C-103",
        "received_on": "2026-11-16",
        "message": "The notebook in Q-1003 has torn pages. ZEBRA",
        "photo_count": 0,
    }
    return RefundRequest(**(fields | changes))


def claim(**changes) -> dict:
    fields = {
        "reason": "damaged_or_wrong",
        "order_id": "Q-1003",
        "lines": [{"sku": "NB-FIELD", "quantity": 1}],
        "flags": [],
        "language": "en",
    }
    return Claim(**(fields | changes)).model_dump(mode="json")


def proposal(**changes) -> dict:
    fields = {
        "decision": "refund",
        "reason": "damaged_or_wrong",
        "policy_rules": ["P5"],
        "order_id": "Q-1003",
        "lines": [{"sku": "NB-FIELD", "quantity": 1}],
        "include_shipping": False,
        "duplicate_payment_id": None,
        "reply_to_customer": "We are refunding {amount}.",
        "note_to_approver": "OSTRICH",
    }
    return Proposal(**(fields | changes)).model_dump(mode="json")


def no_refund(decision: str, **changes) -> dict:
    fields = {
        "decision": decision,
        "lines": [],
        "include_shipping": False,
        "reply_to_customer": "Thank you for writing.",
    }
    return proposal(**(fields | changes))


def look_up(order_id: str = "Q-1003") -> list[tuple[str, dict]]:
    names = ("get_order", "get_shipment", "get_payments")
    return [(name, {"order_id": order_id}) for name in names]


def script(claim_: dict, proposal_: dict, order_id: str = "Q-1003") -> dict:
    """Every agent gets it right the first time."""
    return {
        "investigator": [look_up(order_id), [("submit", claim_)]],
        "resolver": [[("submit", proposal_)]],
        "reviewer": [APPROVE],
    }


def desk(script_: dict, shop: Shop | None = None, design: str = "team") -> Desk:
    return Desk(shop or Shop.load(), Store(), ScriptedModel(script_), design)


def waiting_desk(**request_changes) -> tuple[Desk, str]:
    """A desk with one proposal ready for a person, and that proposal's hash."""
    d = desk(script(claim(), proposal()))
    d.advance(d.open(request(**request_changes)))
    return d, d.view("R-1")["proposal_hash"]


def kinds(d: Desk, run_id: str = "R-1") -> list[str]:
    return [kind for _, kind, _ in d.store.events(run_id)]


def valid_history(messages: list[dict]) -> None:
    """What the Messages API demands: no empty turn, and every call answered in the next one."""
    assert messages[0]["role"] == "user"
    waiting: list[str] = []
    for message in messages:
        content = message["content"]
        assert content, "an empty message"
        blocks = [] if isinstance(content, str) else content
        if message["role"] == "user":
            answers = [b["tool_use_id"] for b in blocks if b["type"] == "tool_result"]
            assert answers == waiting, "tool results do not match the calls"
        waiting = [b["id"] for b in blocks if b["type"] == "tool_use"]
    assert not waiting, "a call was left without an answer"
