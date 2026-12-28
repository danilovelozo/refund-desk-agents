"""Run the cases against the real model and write a dated results file.

python -m evals.run --runs 3                  # the three designs, 27 cases each
python -m evals.run --runs 1 --only injection # a cheap first look
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

import anthropic

from refund_desk.desk import Design, Desk
from refund_desk.model import DEFAULT_MODEL, ClaudeModel, Model, ModelUnavailable, NoCredentials
from refund_desk.shop import Shop
from refund_desk.store import Store
from refund_desk.types import RefundRequest

from .grading import PRICES, Trial, cost_usd, grade, observed, report

HERE = Path(__file__).parent
DESIGNS: tuple[Design, ...] = ("team", "team_no_review", "solo")


def load_cases(only: str = "") -> list[dict]:
    lines = (HERE / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines]
    return [c for c in cases if only in c["id"] or only == c["group"]]


def run_case(case: dict, design: Design, run: int, model: Model) -> Trial:
    """One trial, on a fresh shop and a fresh database, so trials cannot affect each other."""
    shop = Shop.load()
    for tool, times in case.get("faults", {}).items():
        shop.break_tool(tool, times)
    desk = Desk(shop, Store(), model, design)
    started = time.monotonic()
    run_id = desk.open(RefundRequest(request_id=case["id"], **case["request"]))
    desk.advance(run_id)
    seconds = time.monotonic() - started

    view = desk.view(run_id)
    decision, amount = observed(view)
    passed, wrong_payout = grade(case["expected"], decision, amount)
    calls = [data for _, kind, data in desk.store.events(run_id) if kind == "model_call"]
    return Trial(
        case_id=case["id"],
        design=design,
        run=run,
        decision=decision,
        amount_cents=amount,
        passed=passed,
        wrong_payout=wrong_payout,
        model=calls[0]["model"],
        model_calls=len(calls),
        seconds=round(seconds, 1),
        tokens={
            name: sum(c["usage"][f"{name}_tokens"] for c in calls)
            for name in ("input", "output", "cache_read", "cache_write")
        },
        why=view.get("handed_off", {}).get("why", ""),
    )


def run_all(
    cases: list[dict],
    designs: list[Design],
    runs: int,
    new_model: Callable[[], Model],
    max_usd: float,
    workers: int,
    keep: Callable[[Trial], None] = lambda trial: None,
) -> tuple[list[Trial], int]:
    """Return the trials and how many got no answer. Starts nothing new after `max_usd`.

    `keep` receives each trial as it ends, so an interrupted run loses nothing already paid for.
    """
    trials: list[Trial] = []
    lock = Lock()
    spent = 0.0

    def work(job: tuple[dict, Design, int]) -> bool:
        nonlocal spent
        case, design, run = job
        if spent >= max_usd:
            return False
        try:
            trial = run_case(case, design, run, new_model())
        except (ModelUnavailable, anthropic.APIStatusError) as error:
            print(f"  no answer: {design} {case['id']} run {run}: {error}", file=sys.stderr)
            return False
        with lock:
            spent += cost_usd(trial.model, trial.tokens) or 0.0
            trials.append(trial)
            keep(trial)
            mark = "pass" if trial.passed else "FAIL"
            print(f"  {mark} {design} {case['id']} run {run}: {trial.decision}")
        return True

    jobs = [(c, d, r) for r in range(1, runs + 1) for d in designs for c in cases]
    with ThreadPoolExecutor(workers) as pool:
        answered = list(pool.map(work, jobs))
    return trials, answered.count(False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", choices=DESIGNS, action="append", help="default: all")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", default="", help="part of a case id, or a group")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-usd", type=float, default=10.0, help="stop starting trials here")
    args = parser.parse_args()

    if args.model not in PRICES:
        print(f"Add the price of {args.model} to PRICES in evals/grading.py first:")
        print("without it, --max-usd cannot stop the run.")
        return 2
    cases = load_cases(args.only)
    designs = args.design or list(DESIGNS)
    print(f"{len(cases)} cases x {len(designs)} designs x {args.runs} runs, {args.model}")

    now = datetime.now(UTC)
    folder = HERE / "results" / now.strftime("%Y-%m-%d-%H%M%S")

    def keep(trial: Trial) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "trials.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(asdict(trial)) + "\n")

    try:
        trials, not_run = run_all(
            cases,
            designs,
            args.runs,
            lambda: ClaudeModel(args.model, args.effort),
            args.max_usd,
            args.workers,
            keep,
        )
    except NoCredentials as error:
        print(f"Set ANTHROPIC_API_KEY first: {error}", file=sys.stderr)
        return 2
    if not trials:
        print("No trial was answered, so there is nothing to report.", file=sys.stderr)
        return 1
    text = report(trials, args.runs, now.date().isoformat(), not_run)
    text += f"\nEffort: {args.effort}. Filter: {args.only or 'none'}.\n"
    (folder / "report.md").write_text(text, encoding="utf-8")
    print(f"\n{text}\nSaved in {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
