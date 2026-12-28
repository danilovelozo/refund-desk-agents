"""A walk through the flow with no API key.

The agents' answers below were written by hand. Everything else is the real code: the state
machine, the lookups, the guard, the approval and the payment. The script makes two mistakes on
purpose, so that both safety nets can be seen working.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .desk import Desk, NotAllowed
from .model import ScriptedModel
from .money import format_brl
from .shop import Shop
from .store import Store
from .types import RefundRequest

ORDER = {"order_id": "Q-1003"}
CLAIM = {
    "reason": "damaged_or_wrong",
    "order_id": "Q-1003",
    "lines": [{"sku": "NB-FIELD", "quantity": 1}],
    "flags": [],
    "language": "en",
}
PROPOSAL = {
    "decision": "refund",
    "reason": "damaged_or_wrong",
    "policy_rules": ["P5"],
    "order_id": "Q-1003",
    "lines": [{"sku": "NB-FIELD", "quantity": 1}],
    "include_shipping": False,
    "duplicate_payment_id": None,
    "reply_to_customer": "I'm sorry the notebook arrived with torn pages. We are refunding "
    "{amount} for it. You don't need to send it back.",
    "note_to_approver": "Notebook damaged on arrival, reported 2 days after delivery.",
}
SCRIPT = {
    "investigator": [
        [("get_order", ORDER), ("get_shipment", ORDER), ("get_payments", ORDER)],
        [("submit", CLAIM)],
    ],
    "resolver": [
        # Mistake 1: refunds the shipping although only one of three items is damaged.
        [("submit", PROPOSAL | {"include_shipping": True})],
        # Fixed the money. Mistake 2: "you don't need to send it back" is nowhere in the policy.
        [("submit", PROPOSAL)],
        [
            (
                "submit",
                PROPOSAL
                | {
                    "reply_to_customer": "I'm sorry the notebook arrived with torn pages. "
                    "We are refunding {amount} for it."
                },
            )
        ],
    ],
    "reviewer": [
        [("submit", {"verdict": "revise", "findings": ["reply_promises_too_much"]})],
        [("submit", {"verdict": "approve", "findings": []})],
    ],
}


def play_demo(pause: float = 0.0) -> None:
    def say(text: str = "") -> None:
        print(text)
        time.sleep(pause)

    path = Path(__file__).parent / "data" / "example-request.json"
    request = RefundRequest.model_validate_json(path.read_text(encoding="utf-8"))
    desk = Desk(Shop.load(), Store(), ScriptedModel(SCRIPT))

    say("DEMO: the agents' answers are scripted, no language model is called.")
    say("The state machine, the guard, the approval and the payment are the real code.\n")
    say(f'Customer {request.customer_id} writes: "{request.message}"\n')
    run_id = desk.open(request)
    desk.advance(run_id)
    for _, kind, data in desk.store.events(run_id):
        if line := _describe(kind, data):
            say(line)

    view = desk.view(run_id)
    say(f"\nThe agents stop here. State: {view['state']}")
    say(f"Proposal {view['proposal_hash']}: refund {format_brl(view['amount_cents'])}\n")

    say("Someone approves an older version of the proposal:")
    try:
        desk.approve(run_id, "ana", "0000000000000000")
    except NotAllowed as error:
        say(f"  refused: {error}")
    say("Ana approves the one on the screen, twice, because the page was slow:")
    for _ in range(2):
        say(f"  state: {desk.approve(run_id, 'ana', view['proposal_hash'])}")
    kinds = [kind for _, kind, _ in desk.store.events(run_id)]
    say(f"  refunds paid: {kinds.count('refund_paid')}")
    reply = next(d["text"] for _, kind, d in desk.store.events(run_id) if kind == "reply_released")
    say(f'\nReply released: "{reply}"')


def _describe(kind: str, data: dict) -> str | None:
    if kind == "tool_call":
        return f"  {data['agent']} looks up {data['tool']}({data['arguments']['order_id']})"
    if kind == "submission":
        output, agent = data["output"], data["agent"]
        if data["problems"]:
            return f"  {agent} submits, and the guard refuses:\n    - " + "\n    - ".join(
                data["problems"]
            )
        if agent == "reviewer":
            found = f" {json.dumps(output['findings'])}" if output["findings"] else ""
            return f"  reviewer says: {output['verdict']}{found}"
        what = output["reason"] if agent == "investigator" else output["decision"]
        return f"  {agent} submits: {what}"
    return None
