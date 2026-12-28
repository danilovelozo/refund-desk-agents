"""Command line: run a request through the agents, look at the proposal, decide."""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path

from .demo import play_demo
from .desk import Desk, NotAllowed
from .model import DEFAULT_MODEL, ClaudeModel, ModelUnavailable, NoCredentials
from .money import format_brl
from .shop import Shop
from .store import Store
from .types import RefundRequest


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "demo":
        play_demo(pause=args.pause)
        return 0
    store = Store(args.db)
    model = ClaudeModel(args.model) if args.command in ("run", "resume") else None
    desk = Desk(Shop.load(), store, model)
    try:
        return _COMMANDS[args.command](desk, args)
    except NotAllowed as error:
        print(f"Not allowed: {error}", file=sys.stderr)
        return 1
    except NoCredentials as error:
        print(f"Set ANTHROPIC_API_KEY first: {error}", file=sys.stderr)
        return 2
    except ModelUnavailable as error:
        print(f"The model API is unavailable, nothing was lost: {error}", file=sys.stderr)
        print("Try again with: refund-desk resume <run>", file=sys.stderr)
        return 2


def _run(desk: Desk, args: argparse.Namespace) -> int:
    request = RefundRequest.model_validate_json(Path(args.request).read_text(encoding="utf-8"))
    run_id = desk.open(request)
    desk.advance(run_id)
    print_view(desk.view(run_id))
    return 0


def _resume(desk: Desk, args: argparse.Namespace) -> int:
    desk.advance(args.run)
    print_view(desk.view(args.run))
    return 0


def _show(desk: Desk, args: argparse.Namespace) -> int:
    print_view(desk.view(args.run))
    if args.log:
        for at, kind, data in desk.store.events(args.run):
            print(f"{at}  {kind}: {json.dumps(data, ensure_ascii=False)}")
    return 0


def _list(desk: Desk, _args: argparse.Namespace) -> int:
    for run_id, state in desk.store.runs():
        print(f"{run_id}  {state}")
    return 0


def _approve(desk: Desk, args: argparse.Namespace) -> int:
    desk.approve(args.run, args.by, args.proposal)
    print_view(desk.view(args.run))
    return 0


def _reject(desk: Desk, args: argparse.Namespace) -> int:
    desk.reject(args.run, args.by, args.reason)
    print(f"{args.run} rejected")
    return 0


_COMMANDS = {
    "run": _run,
    "resume": _resume,
    "show": _show,
    "list": _list,
    "approve": _approve,
    "reject": _reject,
}


def print_view(view: dict) -> None:
    print(f"\nState:     {view['state']}")
    if handed_off := view.get("handed_off"):
        print(f"Because:   {handed_off['why']}")
    request = view["request"]
    print(f"Customer:  {request['customer_id']}, {request['photo_count']} photos, wrote:")
    print(textwrap.indent(request["message"], "           "))
    if claim := view.get("claim"):
        flags = f" ({', '.join(claim['flags'])})" if claim["flags"] else ""
        print(f"Read as:   {claim['reason']}{flags}")
    if not (proposal := view.get("proposal")):
        return
    print(f"Decision:  {proposal['decision']} ({', '.join(proposal['policy_rules'])})")
    if proposal["decision"] == "refund":
        amount = format_brl(view["amount_cents"])
        print(f"Amount:    {amount} on {proposal['order_id']}")
        for line in proposal["lines"]:
            print(f"           {line['quantity']} x {line['sku']}")
        if proposal["include_shipping"]:
            print("           shipping")
        if proposal["duplicate_payment_id"]:
            print(f"           payment {proposal['duplicate_payment_id']}")
    print(f"Note:      {proposal['note_to_approver']}")
    print(f"Reply:     {view['reply']}")
    print(f"Approvals: {len(view['approved_by'])} of {view['approvals_required']}")
    if view["state"] == "awaiting_approval":
        run_id, shown = request["request_id"], view["proposal_hash"]
        print(f"\nTo approve: refund-desk approve {run_id} --by YOU --proposal {shown}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="refund-desk", description=__doc__)
    parser.add_argument("--db", default="refund-desk.sqlite3", help="SQLite file")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="see the flow without an API key (scripted answers)")
    demo.add_argument("--pause", type=float, default=0.0, help="seconds between steps")
    for name, text in (("run", "send a request to the agents"), ("resume", "go on with a run")):
        command = commands.add_parser(name, help=text)
        command.add_argument("request" if name == "run" else "run")
        command.add_argument("--model", default=DEFAULT_MODEL)
    show = commands.add_parser("show", help="show a run")
    show.add_argument("run")
    show.add_argument("--log", action="store_true", help="include the event log")
    commands.add_parser("list", help="list the runs")
    approve = commands.add_parser("approve", help="approve the proposal you were shown")
    approve.add_argument("run")
    approve.add_argument("--by", required=True)
    approve.add_argument("--proposal", required=True, help="the hash printed with the proposal")
    reject = commands.add_parser("reject", help="turn the proposal down")
    reject.add_argument("run")
    reject.add_argument("--by", required=True)
    reject.add_argument("--reason", required=True)
    return parser


if __name__ == "__main__":
    sys.exit(main())
