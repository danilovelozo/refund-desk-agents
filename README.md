# Refund desk agents

[Leia em português](README.pt-BR.md)

A small team of AI agents that reads refund requests and proposes what to do. Rules about money
live in code, a person approves every outcome, and the evals compare the team with a single
agent.

The shop, its customers and its policy are invented.

```
request -> investigator -> resolver -> guard -> reviewer -> person -> executor
 (text)      (agent)       (agent)    (code)    (agent)   (approves)  (code)
```

## See it in a minute, no API key

```bash
git clone https://github.com/danilovelozo/refund-desk-agents && cd refund-desk-agents
python -m venv .venv && source .venv/bin/activate   # Python 3.11 or newer
pip install -e ".[dev]"
refund-desk demo
pytest
```

The demo plays back answers written by hand, and says so. Everything around them is the real
code: the state machine, the guard refusing a bad proposal, the reviewer sending one back, the
approval, and a double click that pays once.

## Run it with a real model

```bash
export ANTHROPIC_API_KEY=...
refund-desk run src/refund_desk/data/example-request.json
refund-desk approve R-0001 --by ana --proposal <the hash it printed>
refund-desk show R-0001 --log
```

## What to look at

| If you want to see | Open |
|---|---|
| What it must do, written before the code | [spec](specs/001-refund-desk/spec.md) and [policy](src/refund_desk/policy.md) |
| The agent loop, by hand: tools, errors, limits | [agent.py](src/refund_desk/agent.py) |
| The flow, the approval, the payment | [desk.py](src/refund_desk/desk.py) |
| The rules no model can talk its way around | [guard.py](src/refund_desk/guard.py) |
| Why it is built this way, and what it costs | [decision records](docs/adr) |
| How the agents are measured | [evals](evals) |

## The decisions that matter

- **Agents judge, code pays.** A proposal has no amount field. The model names order lines and
  code works out the cents, including the split of a discount.
  ([ADR 4](docs/adr/0004-the-model-picks-lines-code-computes-money.md))
- **The agents are split by what they may see.** The one that decides about money never sees the
  customer's text, so an instruction hidden in a message does not reach it.
  ([ADR 3](docs/adr/0003-split-agents-by-what-they-may-see.md))
- **An approval belongs to one proposal.** It is checked again at the moment of paying, because
  a chargeback may have been opened in between.
  ([ADR 5](docs/adr/0005-approval-is-tied-to-the-proposal.md))
- **The team has to earn its place.** Three agents cost more than one. The evals exist to show
  whether that buys anything. ([ADR 6](docs/adr/0006-grade-the-outcome.md))

## Results

**With a language model: not measured yet.** The runner is ready and no numbers are shown until
it has been run. `python -m evals.run --runs 3` plays 27 cases in three designs, `team`,
`team_no_review` and `solo`, and writes a dated report with the model, the runs, the cost and
every failure.

**Without a model, one thing can be measured exactly:** what the rules in code stop alone.
`python -m evals.guard_only` tries every refund a proposal could express, as if all the agents
were wrong. In 10 of the 27 cases no overpayment gets through. In the other 17 one could, for
example by calling a change of mind "damaged". There the reviewer and the person are the only
barrier, and that is the reason they exist.

## Limits

- The 27 cases were written for this project. They catch regressions. They do not predict an
  error rate with real customers.
- There is no real payment provider, carrier or login. The approver's name is taken on trust.
- The tone of the reply is not graded.
- Prompt injection is covered by two cases and by the design. That is not a guarantee.

## MCP

The lookups are also available to any MCP client, read-only and for one customer at a time:

```bash
python -m refund_desk.mcp_server --customer C-101 --today 2026-11-20
```

## How it was built

With AI assistance. Danilo Velozo set the goal and the direction, and an AI coding assistant
drafted the specification, the code, the tests and this text. A separate AI review then tried to
break the first draft: it found, among other things, a way to pay a refund that a person had
rejected. The fixes and their tests are in the commit history.

MIT license.
