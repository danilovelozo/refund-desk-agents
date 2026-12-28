"""The agents: what each one is told, which tools it holds and what it must hand in.

The input each one receives is built in `desk.py`. Who sees what is ADR 0003.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .agent import Agent
from .tools import Tool
from .types import Claim, Evidence, Flag, Proposal, Reason, Verdict

HERE = Path(__file__).parent
POLICY = (HERE / "policy.md").read_text(encoding="utf-8")


def _prompt(name: str) -> str:
    text = (HERE / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    return text.replace("{policy}", POLICY)


def investigator(tools: list[Tool]) -> Agent:
    return Agent("investigator", _prompt("investigator"), Claim, tools, check=claim_is_supported)


def resolver(check: Callable[[Proposal], list[str]]) -> Agent:
    return Agent(
        "resolver", _prompt("resolver"), Proposal, check=lambda output, _evidence: check(output)
    )


def reviewer() -> Agent:
    return Agent("reviewer", _prompt("reviewer"), Verdict, check=verdict_is_coherent)


def solo(tools: list[Tool], check: Callable[[Proposal], list[str]]) -> Agent:
    return Agent(
        "solo", _prompt("solo"), Proposal, tools, check=lambda output, _evidence: check(output)
    )


def claim_is_supported(claim: Claim, evidence: list[Evidence]) -> list[str]:
    """The resolver only knows what was looked up, so the lookups have to be there."""
    if (claim.order_id is None) != (Flag.ORDER_UNCLEAR in claim.flags):
        return ["order_id is null when, and only when, the flag order_unclear is set"]
    if claim.order_id is None:
        return []
    needed = ["get_order", "get_payments"]
    if claim.reason is not Reason.DUPLICATE_CHARGE:
        needed.append("get_shipment")
    problems = []
    for tool in needed:
        tries = [
            e for e in evidence if e.tool == tool and e.arguments.get("order_id") == claim.order_id
        ]
        if not any(e.ok for e in tries) and len(tries) < 2:
            problems.append(f"look up {tool} for {claim.order_id} before submitting")
    return problems


def verdict_is_coherent(verdict: Verdict, _evidence: list[Evidence]) -> list[str]:
    if verdict.verdict == "approve" and verdict.findings:
        return ["an approval has no findings"]
    if verdict.verdict == "revise" and not verdict.findings:
        return ["a revision needs at least one finding"]
    return []
