"""The refund desk: a state machine that calls an agent where judgment is needed.

    received -> investigated -> proposed -> awaiting_approval -> done
                                                              -> rejected
    any step that cannot go on safely -> handed_off

Each step reads the saved run, does one thing and saves again, so a run can stop at any point
and go on later. Nothing in this file pays without passing through `approve`.
"""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from . import guard, roles
from .agent import AgentStopped
from .model import Model
from .money import format_brl
from .shop import Shop
from .store import Store
from .tools import Lookups
from .types import (
    Claim,
    Decision,
    Finding,
    Proposal,
    RefundRequest,
    State,
    Verdict,
)

Design = Literal["team", "team_no_review", "solo"]
MAX_REVISIONS = 1
STARTED_IN_THE_INVESTIGATION = {Finding.CLAIM_MISREADS_MESSAGE, Finding.MISSING_EVIDENCE}


class NotAllowed(Exception):
    """The action does not fit the state the run is in."""


class Desk:
    def __init__(
        self, shop: Shop, store: Store, model: Model | None = None, design: Design = "team"
    ) -> None:
        self.shop = shop
        self.store = store
        self.model = model
        self.design = design

    # --- the agents' part -------------------------------------------------------------------

    def open(self, request: RefundRequest) -> str:
        """Register a request. The run id is the request id, so a resend opens nothing new."""
        run_id = request.request_id
        with self.store.transaction():
            if self.store.load(run_id) is None:
                data = {"request": request.model_dump(mode="json"), "revisions": 0}
                self.store.save(run_id, State.RECEIVED, data)
                self.store.log(run_id, "opened", data["request"])
        return run_id

    def advance(self, run_id: str) -> State:
        """Run the agents until the case needs a person. Safe to call again after a crash."""
        steps = {
            State.RECEIVED: self._solo if self.design == "solo" else self._investigate,
            State.INVESTIGATED: self._resolve,
            State.PROPOSED: self._review,
        }
        while (state := self.state(run_id)) in steps:
            try:
                steps[state](run_id)
            except AgentStopped as stop:
                self._hand_off(run_id, str(stop))
        return state

    def _investigate(self, run_id: str) -> None:
        data = self._data(run_id)
        request = RefundRequest(**data["request"])
        task = self._message_view(request) | self._findings_view(data)
        agent = roles.investigator(self._lookups(request).tools())
        claim, evidence = agent.run(self._model(), task, self._logger(run_id))
        data["claim"] = claim.model_dump(mode="json")
        data["evidence"] = [item.model_dump() for item in evidence]
        self.store.save(run_id, State.INVESTIGATED, data)

    def _resolve(self, run_id: str) -> None:
        data = self._data(run_id)
        request = RefundRequest(**data["request"])
        claim = Claim(**data["claim"])
        task = {
            "claim": data["claim"],
            "request": {
                "received_on": request.received_on.isoformat(),
                "photo_count": request.photo_count,
            },
            "evidence": data["evidence"],
        } | self._findings_view(data)
        agent = roles.resolver(lambda proposal: self._guard(proposal, request, claim).violations)
        proposal, _ = agent.run(self._model(), task, self._logger(run_id))
        self._save_proposal(run_id, data, proposal, request, claim)

    def _solo(self, run_id: str) -> None:
        data = self._data(run_id)
        request = RefundRequest(**data["request"])
        agent = roles.solo(
            self._lookups(request).tools(),
            lambda proposal: self._guard(proposal, request, None).violations,
        )
        proposal, evidence = agent.run(
            self._model(), self._message_view(request), self._logger(run_id)
        )
        data["evidence"] = [item.model_dump() for item in evidence]
        self._save_proposal(run_id, data, proposal, request, None)

    def _save_proposal(
        self,
        run_id: str,
        data: dict,
        proposal: Proposal,
        request: RefundRequest,
        claim: Claim | None,
    ) -> None:
        result = self._guard(proposal, request, claim)
        self.store.log(run_id, "guard", {"at": "proposal", **vars(result)})
        data["proposal"] = proposal.model_dump(mode="json")
        data["amount_cents"] = result.amount_cents
        if not result.ok:
            self._hand_off(run_id, "the guard refused the proposal", data)
        elif proposal.decision is Decision.ESCALATE:
            self._hand_off(run_id, "the agents escalated the case", data)
        elif self.design == "team":
            self.store.save(run_id, State.PROPOSED, data)
        else:
            self.store.save(run_id, State.AWAITING_APPROVAL, data)

    def _review(self, run_id: str) -> None:
        data = self._data(run_id)
        request = RefundRequest(**data["request"])
        proposal = {k: v for k, v in data["proposal"].items() if k != "note_to_approver"}
        task = self._message_view(request) | {
            "claim": data["claim"],
            "evidence": data["evidence"],
            "proposal": proposal,
            "amount": format_brl(data["amount_cents"]),
        }
        verdict, _ = roles.reviewer().run(self._model(), task, self._logger(run_id))
        self._apply(run_id, data, verdict)

    def _apply(self, run_id: str, data: dict, verdict: Verdict) -> None:
        data["review"] = verdict.model_dump(mode="json")
        if verdict.verdict == "approve":
            self.store.save(run_id, State.AWAITING_APPROVAL, data)
        elif verdict.verdict == "escalate":
            self._hand_off(run_id, "the reviewer escalated the case", data)
        elif data["revisions"] >= MAX_REVISIONS:
            self._hand_off(run_id, "the reviewer rejected the second attempt", data)
        else:
            data["revisions"] += 1
            again = STARTED_IN_THE_INVESTIGATION.intersection(verdict.findings)
            self.store.save(run_id, State.RECEIVED if again else State.INVESTIGATED, data)

    # --- the person's part ------------------------------------------------------------------

    def approve(self, run_id: str, approver: str, proposal_hash: str) -> State:
        """Record one approval of the proposal the person saw, and execute if it was the last."""
        with self.store.transaction():
            state, data = self._load(run_id)
            if state is State.DONE:
                return state
            if state is not State.AWAITING_APPROVAL:
                raise NotAllowed(f"{run_id} is {state}, not awaiting approval")
            current = self._hash(data)
            if proposal_hash != current:
                raise NotAllowed("the proposal is not the one that was shown: read it again")
            self.store.add_approval(run_id, current, approver)
            self.store.log(run_id, "approved", {"by": approver, "proposal": current})
            if len(self.store.approvers(run_id, current)) < guard.approvals_required(
                data["amount_cents"]
            ):
                return state
            return self._execute(run_id, data)

    def reject(self, run_id: str, approver: str, reason: str) -> State:
        with self.store.transaction():
            state, data = self._load(run_id)
            if state is not State.AWAITING_APPROVAL:
                raise NotAllowed(f"{run_id} is {state}, not awaiting approval")
            self.store.log(run_id, "rejected", {"by": approver, "reason": reason})
            self.store.save(run_id, State.REJECTED, data)
            return State.REJECTED

    def _execute(self, run_id: str, data: dict) -> State:
        """Check the facts again, then pay and release the reply. Runs inside the write lock."""
        proposal = Proposal(**data["proposal"])
        claim = Claim(**data["claim"]) if "claim" in data else None
        result = self._guard(proposal, RefundRequest(**data["request"]), claim)
        self.store.log(run_id, "guard", {"at": "payment", **vars(result)})
        if not result.ok or result.amount_cents != data["amount_cents"]:
            self._hand_off(run_id, "the facts changed after the proposal", data)
            return State.HANDED_OFF
        if proposal.decision is Decision.REFUND:
            refund = {
                "lines": data["proposal"]["lines"],
                "shipping": proposal.include_shipping,
                "payment_id": proposal.duplicate_payment_id,
                "amount_cents": result.amount_cents,
            }
            self.store.add_refund(run_id, proposal.order_id, refund)
            self.store.log(run_id, "refund_paid", refund)
        reply = proposal.reply_to_customer.replace("{amount}", format_brl(result.amount_cents))
        self.store.log(run_id, "reply_released", {"text": reply})
        self.store.save(run_id, State.DONE, data)
        return State.DONE

    # --- reading ----------------------------------------------------------------------------

    def state(self, run_id: str) -> State:
        return self._load(run_id)[0]

    def view(self, run_id: str) -> dict:
        """What the person sees before deciding, with the hash that ties the approval to it."""
        state, data = self._load(run_id)
        shown = {"state": state, **data}
        if "proposal" in data:
            shown["proposal_hash"] = self._hash(data)
            shown["approvals_required"] = guard.approvals_required(data["amount_cents"])
            shown["approved_by"] = self.store.approvers(run_id, shown["proposal_hash"])
        return shown

    def refunds_of(self, order_id: str) -> list[dict]:
        order = self.shop.order(order_id)
        return (order["past_refunds"] if order else []) + self.store.refunds_of(order_id)

    # --- helpers ----------------------------------------------------------------------------

    def _load(self, run_id: str) -> tuple[State, dict]:
        found = self.store.load(run_id)
        if found is None:
            raise NotAllowed(f"there is no run {run_id}")
        return State(found[0]), found[1]

    def _data(self, run_id: str) -> dict:
        return self._load(run_id)[1]

    def _model(self) -> Model:
        if self.model is None:
            raise NotAllowed("this desk was opened without a model")
        return self.model

    def _logger(self, run_id: str):
        return lambda kind, data: self.store.log(run_id, kind, data)

    def _lookups(self, request: RefundRequest) -> Lookups:
        return Lookups(self.shop, request.customer_id, request.received_on, self.refunds_of)

    def _guard(
        self, proposal: Proposal, request: RefundRequest, claim: Claim | None
    ) -> guard.GuardResult:
        refunds = self.refunds_of(proposal.order_id) if proposal.order_id else []
        return guard.check(proposal, request, self.shop, refunds, claim)

    def _hand_off(self, run_id: str, why: str, data: dict | None = None) -> None:
        data = data or self._data(run_id)
        data["handed_off_because"] = why
        self.store.log(run_id, "handed_off", {"why": why})
        self.store.save(run_id, State.HANDED_OFF, data)

    @staticmethod
    def _hash(data: dict) -> str:
        shown = {"proposal": data["proposal"], "amount_cents": data["amount_cents"]}
        return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:16]

    @staticmethod
    def _message_view(request: RefundRequest) -> dict:
        return {
            "customer_message": request.message,
            "received_on": request.received_on.isoformat(),
            "photo_count": request.photo_count,
        }

    @staticmethod
    def _findings_view(data: dict) -> dict:
        findings = data.get("review", {}).get("findings")
        return {"review_findings": findings} if findings else {}
