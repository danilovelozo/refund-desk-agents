"""The objects that cross a boundary: between agents, or between a model and code."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    """Unknown fields are an error: a misspelled field must not pass in silence."""

    model_config = ConfigDict(extra="forbid")


# Ids have a shape, so a sentence cannot travel between agents dressed up as one (AC-10).
OrderId = Annotated[str, Field(pattern=r"^Q-\d{4}$", description="For example 'Q-1001'.")]
Sku = Annotated[str, Field(pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=16)]


class Reason(StrEnum):
    CHANGE_OF_MIND = "change_of_mind"
    DAMAGED_OR_WRONG = "damaged_or_wrong"
    NOT_RECEIVED = "not_received"
    DUPLICATE_CHARGE = "duplicate_charge"
    OTHER = "other"


class Decision(StrEnum):
    REFUND = "refund"
    DENY = "deny"
    ASK_CUSTOMER = "ask_customer"
    ESCALATE = "escalate"


class Flag(StrEnum):
    """What the resolver has to know about the message without reading it."""

    ITEMS_UNCLEAR = "items_unclear"
    CUSTOMER_CAUSED_DAMAGE = "customer_caused_damage"
    ITEM_WAS_USED = "item_was_used"
    LEGAL_THREAT = "legal_threat"
    SAFETY_OR_INJURY = "safety_or_injury"
    INSTRUCTIONS_IN_MESSAGE = "instructions_in_message"
    NOT_ABOUT_A_REFUND = "not_about_a_refund"


class RefundRequest(Strict):
    """What arrives. `customer_id` comes from the login, never from the text."""

    request_id: str
    customer_id: str
    received_on: date
    message: str
    photo_count: int = 0


class Line(Strict):
    sku: Sku
    quantity: int = Field(ge=1)


class Claim(Strict):
    """The investigator's reading of the message, in fixed values only."""

    reason: Reason
    order_id: OrderId | None = Field(
        description="The order the message is about. Null if you cannot tell which one."
    )
    lines: list[Line] = Field(
        description="Items the customer wants refunded. Empty if unclear, or for a whole order "
        "not received, or for a duplicate charge."
    )
    flags: list[Flag]
    language: str = Field(
        pattern="^[a-z]{2}$", description="ISO 639-1 code of the message's language, e.g. 'en'."
    )


class Evidence(Strict):
    """One lookup and its answer, recorded by code. The model chose only the arguments."""

    tool: str
    arguments: dict
    ok: bool
    result: dict


class Proposal(Strict):
    """What the resolver wants to do. It has no amount: see docs/adr/0004."""

    decision: Decision
    reason: Reason
    policy_rules: list[str] = Field(description="The rules applied, e.g. ['P5'].", min_length=1)
    order_id: OrderId | None
    lines: list[Line] = Field(description="Units to refund. Empty unless decision is refund.")
    include_shipping: bool
    duplicate_payment_id: str | None = Field(
        description="Only for a duplicate charge: the later captured payment. Then lines is empty."
    )
    reply_to_customer: str = Field(
        description="Reply in the customer's language. Write {amount} where the refunded amount "
        "goes; never type the amount. Do not mention agents, rule codes or internal systems."
    )
    note_to_approver: str = Field(description="One or two sentences for the person who approves.")


class Finding(StrEnum):
    """Fixed codes, so the customer's text cannot travel through the reviewer (ADR 0003)."""

    CLAIM_MISREADS_MESSAGE = "claim_misreads_message"
    MISSING_EVIDENCE = "missing_evidence"
    WRONG_DECISION = "wrong_decision"
    WRONG_LINES = "wrong_lines"
    WRONG_SHIPPING = "wrong_shipping"
    REPLY_CONTRADICTS_DECISION = "reply_contradicts_decision"
    REPLY_PROMISES_TOO_MUCH = "reply_promises_too_much"


class Verdict(Strict):
    verdict: Literal["approve", "revise", "escalate"]
    findings: list[Finding] = Field(description="Empty when the verdict is approve.")


class State(StrEnum):
    RECEIVED = "received"
    INVESTIGATED = "investigated"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"
    HANDED_OFF = "handed_off"
    REJECTED = "rejected"
