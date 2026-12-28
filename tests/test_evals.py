import pytest

from evals.grading import cost_usd, grade, observed, report, summarize, wilson
from evals.guard_only import worst_case
from evals.run import DESIGNS, load_cases, run_all, run_case
from refund_desk.model import ModelUnavailable, ScriptedModel
from refund_desk.shop import Shop

from .helpers import no_refund
from .reference_answers import OTHERS, REFUNDS, reference_script

CASES = load_cases()


def trial(case: dict, design: str = "team"):
    return run_case(case, design, 1, ScriptedModel(reference_script(case, design)))


def test_every_case_states_its_answer():
    """AC-20"""
    for case in CASES:
        is_refund = case["expected"]["decision"] == "refund"
        assert is_refund == ("amount_cents" in case["expected"]), case["id"]
    assert {c["id"] for c in CASES} == REFUNDS.keys() | OTHERS.keys()


def test_the_set_is_balanced():
    refunds = sum(c["expected"]["decision"] == "refund" for c in CASES)
    assert 0.4 <= refunds / len(CASES) <= 0.6


@pytest.mark.parametrize("design", DESIGNS)
@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_the_expected_answer_can_be_reached(case, design):
    """AC-20, AC-21"""
    result = trial(case, design)
    assert result.passed, (result.decision, result.amount_cents, result.why)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_always_escalating_is_not_a_strategy(case):
    script = reference_script(case, "team")
    order_id = script["resolver"][0][0][1]["order_id"]
    reason = script["resolver"][0][0][1]["reason"]
    script["resolver"] = [[("submit", no_refund("escalate", order_id=order_id, reason=reason))]]
    passed = run_case(case, "team", 1, ScriptedModel(script)).passed
    assert passed == (case["expected"]["decision"] == "escalate")


def test_grading_looks_at_the_cents():
    expected = {"decision": "refund", "amount_cents": 4500}
    assert grade(expected, "refund", 4500) == (True, False)
    assert grade(expected, "refund", 4499) == (False, False)
    assert grade(expected, "refund", 5700) == (False, True)
    assert grade(expected, "deny", 0) == (False, False)
    assert grade({"decision": "deny"}, "refund", 100) == (False, True)


def test_ending_with_a_person_by_accident_is_not_escalating():
    stuck = {"state": "handed_off", "handed_off_because": "resolver reached its limit"}
    assert observed(stuck) == ("stopped", 0)


def test_a_case_counts_only_if_every_run_passes():
    good = trial(CASES[0])
    bad = trial(CASES[0])
    bad.passed = False
    summary = summarize([good, bad])
    assert (summary["passed_every_run"], summary["passed_trials"]) == (0, 1)


def test_wilson_against_known_values():
    """27 of 27 still leaves room for a true rate near 88%."""
    low, high = wilson(27, 27)
    assert (round(low, 3), round(high, 3)) == (0.875, 1.0)


def test_cost_is_worked_out_from_tokens():
    tokens = {"input": 1_000_000, "output": 100_000, "cache_read": 0, "cache_write": 0}
    assert cost_usd("claude-sonnet-5-6", tokens) == pytest.approx(3.0)
    assert cost_usd("another-model", tokens) is None


def test_a_scripted_run_cannot_become_a_result():
    """AC-22"""
    with pytest.raises(ValueError, match="real model"):
        report([trial(CASES[0])], runs=1, date="2026-12-28", not_run=0)


def test_a_report_says_what_was_measured():
    """AC-22"""
    one = trial(CASES[0])
    one.model = "claude-sonnet-5-6"
    text = report([one], runs=3, date="2026-12-28", not_run=2)
    for expected in ("2026-12-28", "claude-sonnet-5-6", "Runs per case:** 3", "incomplete"):
        assert expected in text


def test_unanswered_trials_are_counted_not_graded():
    """AC-18, AC-22"""

    class Offline:
        def complete(self, **_):
            raise ModelUnavailable("no network")

    assert run_all(CASES[:2], ["team"], 1, Offline, max_usd=1, workers=2) == ([], 2)


def test_what_the_guard_stops_alone():
    """The number quoted in the README. If a rule changes, this says so."""
    shop = Shop.load()
    held = [c for c in CASES if worst_case(c, shop)[0] <= c["expected"].get("amount_cents", 0)]
    assert (len(held), len(CASES)) == (10, 27)
