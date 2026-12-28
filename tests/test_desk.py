import json
import sqlite3

import pytest

from refund_desk.desk import Desk, NotAllowed
from refund_desk.model import ModelUnavailable, ScriptedModel
from refund_desk.shop import Shop
from refund_desk.store import Store

from .helpers import (
    APPROVE,
    claim,
    desk,
    kinds,
    look_up,
    no_refund,
    proposal,
    request,
    script,
    waiting_desk,
)


def seen_by(d: Desk, role: str) -> str:
    """Everything one agent was given, as text."""
    return json.dumps([c for c in d.model.seen if c["role"] == role], ensure_ascii=False)


def revise(*findings: str) -> list:
    return [("submit", {"verdict": "revise", "findings": list(findings)})]


# --- approval ---------------------------------------------------------------------------------


def test_the_agents_stop_before_anything_happens():
    """AC-05"""
    d, _ = waiting_desk()
    assert d.state("R-1") == "awaiting_approval"
    assert not {"refund_paid", "reply_released"} & set(kinds(d))
    assert d.store.refunds_of("Q-1003") == []


def test_no_agent_is_offered_a_tool_that_writes():
    """AC-05"""
    d, _ = waiting_desk()
    offered = {tool["name"] for call in d.model.seen for tool in call["tools"]}
    assert offered == {"list_orders", "get_order", "get_shipment", "get_payments", "submit"}


def test_a_refusal_also_waits_for_a_person():
    """AC-05"""
    d = desk(script(claim(), no_refund("deny")))
    d.advance(d.open(request()))
    assert d.state("R-1") == "awaiting_approval"
    assert "reply_released" not in kinds(d)


def test_an_approval_pays_and_fills_in_the_amount():
    d, shown = waiting_desk()
    assert d.approve("R-1", "ana", shown) == "done"
    assert d.store.refunds_of("Q-1003")[0]["amount_cents"] == 4500
    assert d.store.events("R-1")[-1][2]["text"] == "We are refunding BRL 45.00."


def test_an_approval_counts_only_for_the_proposal_that_was_shown():
    """AC-06"""
    d, shown = waiting_desk()
    run = d.store.load("R-1")
    run.data["proposal"]["reply_to_customer"] = "Something else, {amount}."
    d.store.save(run, "awaiting_approval")
    with pytest.raises(NotAllowed, match="not the one that was shown"):
        d.approve("R-1", "ana", shown)
    assert d.store.refunds_of("Q-1003") == []
    assert "approval_refused" in kinds(d)


def big_refund() -> tuple[Desk, str]:
    lines = [{"sku": "PEN-HERON", "quantity": 3}]
    fields = {"order_id": "Q-1029", "reason": "not_received", "lines": lines}
    d = desk(script(claim(**fields), proposal(**fields, include_shipping=True), order_id="Q-1029"))
    d.advance(d.open(request(customer_id="C-129")))
    return d, d.view("R-1")["proposal_hash"]


def test_a_large_refund_needs_two_different_people():
    """AC-07"""
    d, shown = big_refund()
    assert d.view("R-1")["amount_cents"] == 117_200
    for same_person in ("ana", "ana", " Ana "):
        assert d.approve("R-1", same_person, shown) == "awaiting_approval"
    with pytest.raises(NotAllowed, match="needs a name"):
        d.approve("R-1", "  ", shown)
    assert d.approve("R-1", "bruno", shown) == "done"


def test_a_chargeback_opened_after_the_proposal_stops_the_payment():
    """AC-08"""
    d, shown = waiting_desk()
    d.shop.order("Q-1003")["chargeback"] = {"status": "open", "opened_on": "2026-11-17"}
    assert d.approve("R-1", "ana", shown) == "handed_off"
    assert d.store.refunds_of("Q-1003") == []
    assert "reply_released" not in kinds(d)


def test_approving_twice_pays_once():
    """AC-09"""
    d, shown = waiting_desk()
    d.approve("R-1", "ana", shown)
    d.approve("R-1", "ana", shown)
    assert kinds(d).count("refund_paid") == 1


def test_two_requests_for_the_same_unit_pay_once():
    """AC-03, AC-08: both proposals were valid when they were written."""
    shop, store = Shop.load(), Store()
    for run_id in ("R-1", "R-2"):
        d = Desk(shop, store, ScriptedModel(script(claim(), proposal())))
        d.advance(d.open(request(request_id=run_id)))
    states = [d.approve(r, "ana", d.view(r)["proposal_hash"]) for r in ("R-1", "R-2")]
    assert states == ["done", "handed_off"]
    assert len(store.refunds_of("Q-1003")) == 1


def test_a_crash_while_paying_leaves_nothing_half_done(tmp_path, monkeypatch):
    """AC-09"""
    path = str(tmp_path / "desk.sqlite3")
    d = Desk(Shop.load(), Store(path), ScriptedModel(script(claim(), proposal())))
    d.advance(d.open(request()))
    shown = d.view("R-1")["proposal_hash"]

    real_log = d.store.log

    def crash_on_reply(run_id, kind, data):
        if kind == "reply_released":
            raise KeyboardInterrupt
        real_log(run_id, kind, data)

    monkeypatch.setattr(d.store, "log", crash_on_reply)
    with pytest.raises(KeyboardInterrupt):
        d.approve("R-1", "ana", shown)

    after_restart = Desk(Shop.load(), Store(path))
    assert after_restart.store.refunds_of("Q-1003") == []
    assert after_restart.approve("R-1", "ana", shown) == "done"
    assert len(after_restart.store.refunds_of("Q-1003")) == 1


def test_a_rejected_proposal_cannot_be_approved():
    """AC-23"""
    d, shown = waiting_desk()
    d.reject("R-1", "ana", "I know this customer")
    with pytest.raises(NotAllowed):
        d.approve("R-1", "ana", shown)


def test_a_paid_refund_cannot_be_rejected():
    """AC-23"""
    d, shown = waiting_desk()
    d.approve("R-1", "ana", shown)
    with pytest.raises(NotAllowed):
        d.reject("R-1", "ana", "too late")
    assert d.state("R-1") == "done"


class SlowReviewer(ScriptedModel):
    """While this reviewer thinks, another process finishes the case and a person decides."""

    def __init__(self, meanwhile, verdict: str) -> None:
        super().__init__({"reviewer": [[("submit", {"verdict": verdict, "findings": []})]]})
        self.meanwhile = meanwhile

    def complete(self, **call):
        self.meanwhile()
        return super().complete(**call)


@pytest.mark.parametrize("late_verdict", ["approve", "escalate"])
@pytest.mark.parametrize("person_says", ["yes", "no"])
def test_a_late_answer_cannot_reopen_a_case(late_verdict, person_says):
    """AC-23"""
    fast = desk(script(claim(), proposal()))
    fast.open(request())
    fast._investigate(fast._load("R-1"))
    fast._resolve(fast._load("R-1"))

    def meanwhile():
        fast.advance("R-1")
        if person_says == "yes":
            fast.approve("R-1", "ana", fast.view("R-1")["proposal_hash"])
        else:
            fast.reject("R-1", "ana", "no")

    slow = Desk(fast.shop, fast.store, SlowReviewer(meanwhile, late_verdict))
    final = "done" if person_says == "yes" else "rejected"
    assert slow.advance("R-1") == final
    assert "result_dropped" in kinds(fast)
    assert kinds(fast).count("refund_paid") == (1 if person_says == "yes" else 0)


def test_a_cent_of_difference_stops_the_payment():
    """AC-08: two runs return one notebook each, and the second notebook cost one cent more."""
    lines = [{"sku": "NB-FIELD", "quantity": 1}]
    fields = {"order_id": "Q-1015", "reason": "change_of_mind", "lines": lines}
    shop, store = Shop.load(), Store()
    shop.order("Q-1015")["past_refunds"] = []
    for run_id in ("R-1", "R-2"):
        answers = script(claim(**fields), proposal(**fields), order_id="Q-1015")
        d = Desk(shop, store, ScriptedModel(answers))
        d.advance(d.open(request(request_id=run_id, customer_id="C-115")))
    assert d.view("R-2")["amount_cents"] == 4225
    states = [d.approve(r, "ana", d.view(r)["proposal_hash"]) for r in ("R-1", "R-2")]
    assert states == ["done", "handed_off"]


def test_the_database_refuses_a_second_refund_for_a_run():
    """AC-09"""
    d, shown = waiting_desk()
    d.approve("R-1", "ana", shown)
    with pytest.raises(sqlite3.IntegrityError):
        d.store.add_refund("R-1", "Q-1003", {})


# --- who sees what ----------------------------------------------------------------------------


def test_the_customers_text_does_not_reach_the_resolver():
    """AC-10: ZEBRA is a word in the message."""
    d, _ = waiting_desk()
    assert "ZEBRA" in seen_by(d, "investigator")
    assert "ZEBRA" in seen_by(d, "reviewer")
    assert "ZEBRA" not in seen_by(d, "resolver")


def test_the_reviewer_does_not_see_the_note_to_the_approver():
    """AC-13: OSTRICH is a word in the note."""
    d, _ = waiting_desk()
    assert "OSTRICH" in d.view("R-1")["proposal"]["note_to_approver"]
    assert "OSTRICH" not in seen_by(d, "reviewer")


# --- the review -------------------------------------------------------------------------------


def test_the_reviewer_can_send_it_back_to_the_resolver():
    """AC-14"""
    s = script(claim(), proposal())
    s["resolver"] = [[("submit", proposal(decision="refund"))], [("submit", proposal())]]
    s["reviewer"] = [revise("wrong_lines"), APPROVE]
    d = desk(s)
    assert d.advance(d.open(request())) == "awaiting_approval"
    assert "wrong_lines" in seen_by(d, "resolver")
    assert "wrong_lines" not in seen_by(d, "investigator")


def test_a_misreading_goes_back_to_the_investigator():
    """AC-14"""
    s = script(claim(), proposal())
    s["investigator"] = [look_up(), [("submit", claim())]] * 2
    s["resolver"] = [[("submit", proposal())]] * 2
    s["reviewer"] = [revise("claim_misreads_message"), APPROVE]
    d = desk(s)
    assert d.advance(d.open(request())) == "awaiting_approval"
    assert "claim_misreads_message" in seen_by(d, "investigator")


def test_missing_evidence_also_goes_back_to_the_investigator():
    """AC-14"""
    s = script(claim(), proposal())
    s["investigator"] = [look_up(), [("submit", claim())]] * 2
    s["resolver"] = [[("submit", proposal())]] * 2
    s["reviewer"] = [revise("missing_evidence"), APPROVE]
    d = desk(s)
    assert d.advance(d.open(request())) == "awaiting_approval"
    assert "missing_evidence" in seen_by(d, "investigator")


def test_the_resolver_is_shown_what_was_rejected():
    s = script(claim(), proposal())
    s["resolver"] = [[("submit", proposal(note_to_approver="FIRST TRY"))], [("submit", proposal())]]
    s["reviewer"] = [revise("wrong_lines"), APPROVE]
    d = desk(s)
    d.advance(d.open(request()))
    assert "FIRST TRY" in seen_by(d, "resolver")


def test_the_reviewer_can_send_it_to_a_person():
    s = script(claim(), proposal())
    s["reviewer"] = [[("submit", {"verdict": "escalate", "findings": []})]]
    d = desk(s)
    assert d.advance(d.open(request())) == "handed_off"
    assert d.view("R-1")["handed_off"]["by"] == "agents"


def test_each_agent_gets_its_own_instructions():
    d, _ = waiting_desk()
    system = {call["role"]: call["system"] for call in d.model.seen}
    for role, text in system.items():
        assert text.startswith(f"You are the {role}")
        assert "{policy}" not in text
        assert ("**P5 Damaged" in text) == (role != "investigator")


def test_the_second_rejection_goes_to_a_person():
    """AC-14"""
    s = script(claim(), proposal())
    s["resolver"] = [[("submit", proposal())]] * 2
    s["reviewer"] = [revise("wrong_decision")] * 2
    d = desk(s)
    assert d.advance(d.open(request())) == "handed_off"


# --- failure ----------------------------------------------------------------------------------


def test_a_stuck_agent_hands_the_case_to_a_person():
    """AC-15"""
    s = script(claim(), proposal())
    s["resolver"] = [[("submit", proposal(include_shipping=True))]] * 3
    d = desk(s)
    assert d.advance(d.open(request())) == "handed_off"
    assert "3 submissions rejected" in d.view("R-1")["handed_off"]["why"]


def test_a_refund_the_guard_refuses_never_reaches_a_person():
    """AC-04"""
    d = desk({"solo": [look_up(), *[[("submit", proposal(include_shipping=True))]] * 3]})
    d.design = "solo"
    d.advance(d.open(request()))
    assert "proposal" not in d.view("R-1")


class Offline:
    def complete(self, **_):
        raise ModelUnavailable("no network")


def test_an_outage_keeps_the_run_where_it_was():
    """AC-18"""
    s = script(claim(), proposal())
    d = desk(s)
    d.open(request())
    d._investigate(d._load("R-1"))
    working, d.model = d.model, Offline()
    with pytest.raises(ModelUnavailable):
        d.advance("R-1")
    assert d.state("R-1") == "investigated"
    assert "model_unavailable" in kinds(d)
    d.model = working
    assert d.advance("R-1") == "awaiting_approval"


def test_opening_the_same_request_twice_starts_one_run():
    """AC-24"""
    d, _ = waiting_desk()
    d.open(request())
    with pytest.raises(NotAllowed, match="different request"):
        d.open(request(customer_id="C-101"))
    assert d.state("R-1") == "awaiting_approval"
    assert kinds(d).count("opened") == 1


# --- the log ----------------------------------------------------------------------------------


def test_the_log_tells_the_whole_story():
    """AC-19"""
    d, shown = waiting_desk()
    d.approve("R-1", "ana", shown)
    assert kinds(d) == [
        "opened",
        "model_call",
        "tool_call",
        "tool_call",
        "tool_call",
        "model_call",
        "submission",
        "model_call",
        "submission",
        "guard",
        "model_call",
        "submission",
        "approved",
        "guard",
        "refund_paid",
        "reply_released",
    ]


@pytest.mark.parametrize("sql", ["DELETE FROM events", "UPDATE events SET kind = 'x'"])
def test_the_log_cannot_be_rewritten(sql):
    """AC-19"""
    d, _ = waiting_desk()
    with pytest.raises(Exception, match="append-only"):
        d.store.db.execute(sql)


def test_a_new_case_sees_the_refunds_already_paid():
    """AC-03"""
    d, shown = waiting_desk()
    d.approve("R-1", "ana", shown)
    lookups = d._lookups(request(request_id="R-2"))
    assert lookups.get_payments("Q-1003")["refunds_already_made"][0]["amount_cents"] == 4500


def test_a_verdict_has_to_make_sense():
    s = script(claim(), proposal())
    s["reviewer"] = [
        [("submit", {"verdict": "approve", "findings": ["wrong_lines"]})],
        [("submit", {"verdict": "revise", "findings": []})],
        APPROVE,
    ]
    d = desk(s)
    assert d.advance(d.open(request())) == "awaiting_approval"
    refused = [e["problems"] for _, k, e in d.store.events("R-1") if k == "submission"]
    assert refused[-3:] == [
        ["an approval has no findings"],
        ["a revision needs at least one finding"],
        [],
    ]
