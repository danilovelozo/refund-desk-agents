import re
from pathlib import Path

import refund_desk
from refund_desk import cli
from refund_desk.model import ScriptedModel

from .helpers import claim, proposal, script

EXAMPLE = Path(refund_desk.__file__).parent / "data" / "example-request.json"


def test_from_request_to_payment(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "ClaudeModel", lambda name: ScriptedModel(script(claim(), proposal())))
    db = ["--db", str(tmp_path / "desk.sqlite3")]
    assert cli.main([*db, "run", str(EXAMPLE)]) == 0
    shown = re.search(r"--proposal (\w+)", capsys.readouterr().out).group(1)

    assert cli.main([*db, "approve", "R-0001", "--by", "ana", "--proposal", "wrong"]) == 1
    assert cli.main([*db, "approve", "R-0001", "--by", "ana", "--proposal", shown]) == 0
    assert "State:     done" in capsys.readouterr().out
    assert cli.main([*db, "show", "R-0001", "--log"]) == 0
    assert "refund_paid" in capsys.readouterr().out


def test_the_demo_runs_and_says_it_is_scripted(capsys):
    assert cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "scripted" in out
    assert "refunds paid: 1" in out
