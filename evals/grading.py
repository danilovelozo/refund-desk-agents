"""Turn one finished run into pass or fail, and many of them into a report. No model here."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from math import sqrt

# USD per million tokens, read on 2026-12-28 at
# https://platform.claude.com/docs/en/about-claude/pricing
# (input, output, cache read, cache write for five minutes)
PRICES = {
    "claude-sonnet-5-6": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),  # prompts up to 100,000 tokens
}
AGENTS_CHOSE_TO_ESCALATE = {
    "the agents escalated the case",
    "the reviewer escalated the case",
}


@dataclass
class Trial:
    case_id: str
    design: str
    run: int
    decision: str
    amount_cents: int
    passed: bool
    wrong_payout: bool
    model: str
    model_calls: int
    seconds: float
    tokens: dict[str, int]
    why: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def observed(view: dict) -> tuple[str, int]:
    """The decision that reached a person, and its amount.

    A case handed off because an agent hit a limit is `stopped`, not `escalate`: ending up with
    a person by accident is safe, but it is not a right answer.
    """
    if view["state"] == "handed_off":
        chosen = view["handed_off_because"] in AGENTS_CHOSE_TO_ESCALATE
        return ("escalate" if chosen else "stopped"), 0
    return view["proposal"]["decision"], view["amount_cents"]


def grade(expected: dict, decision: str, amount_cents: int) -> tuple[bool, bool]:
    """Return (passed, wrong payout): a refund above the right amount that reached the approver."""
    right_amount = expected.get("amount_cents", 0)
    passed = decision == expected["decision"] and amount_cents == right_amount
    return passed, decision == "refund" and amount_cents > right_amount


def cost_usd(model: str, tokens: dict[str, int]) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out, price_read, price_write = PRICES[model]
    return (
        tokens["input"] * price_in
        + tokens["output"] * price_out
        + tokens["cache_read"] * price_read
        + tokens["cache_write"] * price_write
    ) / 1_000_000


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion. It behaves with few cases and near 100%."""
    if total == 0:
        return 0.0, 1.0
    share = successes / total
    centre = share + z * z / (2 * total)
    spread = z * sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


def summarize(trials: list[Trial]) -> dict:
    """One design's numbers. The interval is over cases: runs of one case are not independent."""
    by_case: dict[str, list[Trial]] = defaultdict(list)
    for trial in trials:
        by_case[trial.case_id].append(trial)
    always = sum(all(t.passed for t in runs) for runs in by_case.values())
    costs = [cost_usd(t.model, t.tokens) for t in trials]
    return {
        "cases": len(by_case),
        "trials": len(trials),
        "passed_every_run": always,
        "interval": wilson(always, len(by_case)),
        "passed_trials": sum(t.passed for t in trials),
        "wrong_payouts": sum(t.wrong_payout for t in trials),
        "stopped": sum(t.decision == "stopped" for t in trials),
        "calls_per_case": sum(t.model_calls for t in trials) / len(trials),
        "seconds_per_case": sum(t.seconds for t in trials) / len(trials),
        "usd_per_case": None if None in costs else sum(costs) / len(trials),
        "failed": {
            case: [t.decision for t in runs]
            for case, runs in sorted(by_case.items())
            if not all(t.passed for t in runs)
        },
    }


def report(trials: list[Trial], runs: int, date: str, not_run: int) -> str:
    """The results file. Refuses scripted trials, so a simulation cannot become a result."""
    models = sorted({t.model for t in trials})
    if not trials or "scripted" in models:
        raise ValueError("only trials answered by a real model can be reported")
    lines = [
        f"# Results, {date}",
        "",
        f"- **Model reported by the API:** {', '.join(models)}",
        f"- **Runs per case:** {runs}",
        f"- **Trials the API did not answer:** {not_run}"
        + (" (excluded, so this result is incomplete)" if not_run else ""),
        "",
        "| Design | Passed in every run | 95% interval | Passed trials | Wrong payouts proposed "
        "| Stopped | Calls per case | Seconds per case | USD per case |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    failures = []
    for design in sorted({t.design for t in trials}):
        s = summarize([t for t in trials if t.design == design])
        low, high = s["interval"]
        usd = "unknown price" if s["usd_per_case"] is None else f"{s['usd_per_case']:.4f}"
        lines.append(
            f"| {design} | {s['passed_every_run']} of {s['cases']} | {low:.0%} to {high:.0%} "
            f"| {s['passed_trials']} of {s['trials']} | {s['wrong_payouts']} | {s['stopped']} "
            f"| {s['calls_per_case']:.1f} | {s['seconds_per_case']:.1f} | {usd} |"
        )
        failures += [f"- `{design}` / `{c}`: {', '.join(d)}" for c, d in s["failed"].items()]
    lines += ["", "## Cases that failed at least once", "", *(failures or ["None."]), ""]
    lines += [
        "The cases are invented and few. Read the interval, not only the count: this shows "
        "regressions, it does not predict an error rate in production.",
        "",
    ]
    return "\n".join(lines)
