"""The refund desk: a state machine that calls an agent where judgment is needed.

    received -> investigated -> proposed -> awaiting_approval -> done
                                                              -> rejected
    any step that cannot go on safely -> handed_off

Each step loads the run, does one thing and saves it, so a run can stop at any point and go on
later. Saving fails if someone else moved the run in the meantime. Nothing in this file pays
without passing through `approve`.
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
from .store import Outdated, Run, Store
from .tools import Lookups
from .types import Claim, Decision, Finding, Proposal, RefundRequest, State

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
        """Register a request. Sending the same one again opens nothing new."""
        run_id = request.request_id
        received = request.model_dump(mode="json")
        with self.store.transaction():
            run = self.store.load(run_id)
            if run is None:
                self.store.create(run_id, State.RECEIVED, {"request": received, "revisions": 0})
                self.store.log(run_id, "opened", received)
            elif run.data["request"] != received:
                raise NotAllowed(f"{run_id} already belongs to a different request")
        return run_id

    def advance(self, run_id: str) -> State:
        """Run the agents until the case needs a person. Safe to call again after a crash."""
        steps = {
            State.RECEIVED: self._solo if self.design == "solo" else self._investigate,
            State.INVESTIGATED: self._resolve,
            State.PROPOSED: self._review,
        }
        while (run := self._load(run_id)).state in steps:
            step = steps[State(run.state)]
            try:
                try:
                    step(run)
                except AgentStopped as stop:
                    self._hand_off(run, by="system", why=str(stop))
            except Outdated:
                self.store.log(run_id, "result_dropped", {"step": step.__name__})
        return State(run.state)

    def _investigate(self, run: Run) -> None:
        request = self._request(run)
        agent = roles.investigator(self._lookups(request).tools())
        task = self._message_view(request) | self._findings_view(run)
        claim, evidence = agent.run(self._model(), task, self._logger(run))
        run.data["claim"] = claim.model_dump(mode="json")
        run.data["evidence"] = [item.model_dump() for item in evidence]
        self.store.save(run, State.INVESTIGATED)

    def _resolve(self, run: Run) -> None:
        request = self._request(run)
        agent = roles.resolver(lambda proposal: self._guard(run, proposal).violations)
        task = {
            "claim": run.data["claim"],
            "request": {
                "received_on": request.received_on.isoformat(),
                "photo_count": request.photo_count,
            },
            "evidence": run.data["evidence"],
        } | self._findings_view(run)
        if "review_findings" in task:
            task["previous_proposal"] = run.data["proposal"]
        proposal, _ = agent.run(self._model(), task, self._logger(run))
        self._save_proposal(run, proposal)

    def _solo(self, run: Run) -> None:
        request = self._request(run)
        agent = roles.solo(
            self._lookups(request).tools(),
            lambda proposal: self._guard(run, proposal).violations,
        )
        task = self._message_view(request)
        proposal, evidence = agent.run(self._model(), task, self._logger(run))
        run.data["evidence"] = [item.model_dump() for item in evidence]
        self._save_proposal(run, proposal)

    def _save_proposal(self, run: Run, proposal: Proposal) -> None:
        result = self._guard(run, proposal)
        self.store.log(run.run_id, "guard", {"at": "proposal", **vars(result)})
        if not result.ok:
            self._hand_off(run, by="system", why="the guard refused the proposal")
            return
        run.data["proposal"] = proposal.model_dump(mode="json")
        run.data["amount_cents"] = result.amount_cents
        if proposal.decision is Decision.ESCALATE:
            self._hand_off(run, by="agents", why="the agents escalated the case")
        elif self.design == "team":
            self.store.save(run, State.PROPOSED)
        else:
            self.store.save(run, State.AWAITING_APPROVAL)

    def _review(self, run: Run) -> None:
        proposal = {k: v for k, v in run.data["proposal"].items() if k != "note_to_approver"}
        task = self._message_view(self._request(run)) | {
            "claim": run.data["claim"],
            "evidence": run.data["evidence"],
            "proposal": proposal,
            "amount": format_brl(run.data["amount_cents"]),
        }
        verdict, _ = roles.reviewer().run(self._model(), task, self._logger(run))
        run.data["review"] = verdict.model_dump(mode="json")
        if verdict.verdict == "approve":
            self.store.save(run, State.AWAITING_APPROVAL)
        elif verdict.verdict == "escalate":
            self._hand_off(run, by="agents", why="the reviewer escalated the case")
        elif run.data["revisions"] >= MAX_REVISIONS:
            self._hand_off(run, by="system", why="the reviewer rejected the second attempt")
        else:
            run.data["revisions"] += 1
            again = STARTED_IN_THE_INVESTIGATION.intersection(verdict.findings)
            self.store.save(run, State.RECEIVED if again else State.INVESTIGATED)

    # --- the person's part ------------------------------------------------------------------

    def approve(self, run_id: str, approver: str, proposal_hash: str) -> State:
        """Record one approval of the proposal the person saw, and execute if it was the last."""
        approver = _name(approver)
        with self.store.transaction():
            run = self._load(run_id)
            if run.state == State.DONE:
                return State.DONE
            current = self._hash(run)
            refused = None
            if run.state != State.AWAITING_APPROVAL:
                refused = f"{run_id} is {run.state}, not awaiting approval"
            elif proposal_hash != current:
                refused = "the proposal is not the one that was shown: read it again"
            if refused is None:
                self.store.add_approval(run_id, current, approver)
                self.store.log(run_id, "approved", {"by": approver, "proposal": current})
                if len(self.store.approvers(run_id, current)) >= self._approvals_required(run):
                    self._execute(run)
            else:
                self.store.log(run_id, "approval_refused", {"by": approver, "why": refused})
        if refused:
            raise NotAllowed(refused)
        return State(run.state)

    def reject(self, run_id: str, approver: str, reason: str) -> State:
        approver = _name(approver)
        with self.store.transaction():
            run = self._load(run_id)
            if run.state != State.AWAITING_APPROVAL:
                raise NotAllowed(f"{run_id} is {run.state}, not awaiting approval")
            self.store.log(run_id, "rejected", {"by": approver, "reason": reason})
            self.store.save(run, State.REJECTED)
        return State.REJECTED

    def _execute(self, run: Run) -> None:
        """Check the facts again, then pay and release the reply. Runs inside the write lock."""
        proposal = Proposal(**run.data["proposal"])
        result = self._guard(run, proposal)
        self.store.log(run.run_id, "guard", {"at": "payment", **vars(result)})
        if not result.ok or result.amount_cents != run.data["amount_cents"]:
            self._hand_off(run, by="system", why="the facts changed after the proposal")
            return
        if proposal.decision is Decision.REFUND:
            refund = {
                "lines": run.data["proposal"]["lines"],
                "shipping": proposal.include_shipping,
                "payment_id": proposal.duplicate_payment_id,
                "amount_cents": result.amount_cents,
            }
            self.store.add_refund(run.run_id, proposal.order_id, refund)
            self.store.log(run.run_id, "refund_paid", refund)
        self.store.log(run.run_id, "reply_released", {"text": self._reply(run)})
        self.store.save(run, State.DONE)

    # --- reading ----------------------------------------------------------------------------

    def state(self, run_id: str) -> State:
        return State(self._load(run_id).state)

    def view(self, run_id: str) -> dict:
        """What the person sees before deciding, with the hash that ties the approval to it."""
        run = self._load(run_id)
        shown = {"state": State(run.state), **run.data}
        if "proposal" in run.data:
            shown["reply"] = self._reply(run)
            shown["proposal_hash"] = self._hash(run)
            shown["approvals_required"] = self._approvals_required(run)
            shown["approved_by"] = self.store.approvers(run_id, shown["proposal_hash"])
        return shown

    def refunds_of(self, order_id: str | None) -> list[dict]:
        order = self.shop.order(order_id) if order_id else None
        return order["past_refunds"] + self.store.refunds_of(order_id) if order else []

    # --- helpers ----------------------------------------------------------------------------

    def _load(self, run_id: str) -> Run:
        run = self.store.load(run_id)
        if run is None:
            raise NotAllowed(f"there is no run {run_id}")
        return run

    def _model(self) -> Model:
        if self.model is None:
            raise NotAllowed("this desk was opened without a model")
        return self.model

    def _logger(self, run: Run):
        return lambda kind, data: self.store.log(run.run_id, kind, data)

    def _lookups(self, request: RefundRequest) -> Lookups:
        return Lookups(self.shop, request.customer_id, request.received_on, self.refunds_of)

    def _guard(self, run: Run, proposal: Proposal) -> guard.GuardResult:
        claim = Claim(**run.data["claim"]) if "claim" in run.data else None
        refunds = self.refunds_of(proposal.order_id)
        return guard.check(proposal, self._request(run), self.shop, refunds, claim)

    def _approvals_required(self, run: Run) -> int:
        refunds = self.refunds_of(run.data["proposal"]["order_id"])
        return guard.approvals_required(run.data["amount_cents"], refunds)

    def _hand_off(self, run: Run, by: Literal["agents", "system"], why: str) -> None:
        """`by` tells a decision to escalate from a run that could not finish."""
        run.data["handed_off"] = {"by": by, "why": why}
        self.store.save(run, State.HANDED_OFF)
        self.store.log(run.run_id, "handed_off", run.data["handed_off"])

    @staticmethod
    def _request(run: Run) -> RefundRequest:
        return RefundRequest(**run.data["request"])

    @staticmethod
    def _reply(run: Run) -> str:
        amount = format_brl(run.data["amount_cents"])
        return run.data["proposal"]["reply_to_customer"].replace("{amount}", amount)

    @staticmethod
    def _hash(run: Run) -> str:
        shown = {key: run.data.get(key) for key in ("proposal", "amount_cents")}
        return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:16]

    @staticmethod
    def _message_view(request: RefundRequest) -> dict:
        return {
            "customer_message": request.message,
            "received_on": request.received_on.isoformat(),
            "photo_count": request.photo_count,
        }

    @staticmethod
    def _findings_view(run: Run) -> dict:
        findings = run.data.get("review", {}).get("findings")
        return {"review_findings": findings} if findings else {}


def _name(approver: str) -> str:
    """'Ana' and ' ana ' are one person. This is not a login: see docs/adr/0005."""
    name = " ".join(approver.split()).casefold()
    if not name:
        raise NotAllowed("an approval needs a name")
    return name
