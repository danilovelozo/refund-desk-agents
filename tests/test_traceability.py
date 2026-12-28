"""Every acceptance criterion in the spec is cited by a test, and no test cites a ghost."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
CITED = re.compile(r"AC-\d\d")


def test_every_criterion_has_a_test():
    spec = (ROOT / "specs/001-refund-desk/spec.md").read_text(encoding="utf-8")
    defined = set(re.findall(r"^- \*\*(AC-\d\d)\*\*", spec, flags=re.MULTILINE))
    tests = [p for p in (ROOT / "tests").glob("test_*.py") if p != Path(__file__)]
    cited = {ac for path in tests for ac in CITED.findall(path.read_text(encoding="utf-8"))}
    assert defined
    assert defined - cited == set(), "criteria without a test"
    assert cited - defined == set(), "tests that cite a criterion the spec does not have"
