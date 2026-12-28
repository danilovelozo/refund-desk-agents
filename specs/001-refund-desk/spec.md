# Spec 001: refund desk

Status: implemented in v0.1. Written before the code. Every acceptance criterion below is
cited by at least one test, and `tests/test_traceability.py` fails if one is not.

## Problem

Customers of Quillfern, a fictional online stationery shop, write in free text to ask for
their money back. Someone has to work out what they mean, look up the order, apply the
[refund policy](../../src/refund_desk/policy.md) and pay the right amount, once.

Reading the message needs judgment. Paying the right amount, once, does not. The design
keeps those two apart.

## Goal

Take a request from free text to a proposal a person can approve in seconds, and execute the
approved proposal exactly once.

## Out of scope for v0.1

- Real payment, carrier or e-mail integrations. The shop is a JSON file.
- A user interface. There is a command line.
- Grading the tone of the reply. The evals grade the decision and the money.
- Learning from past decisions.

## Flow

```
request -> investigator -> resolver -> guard -> reviewer -> person -> executor
 (text)      (agent)       (agent)    (code)    (agent)   (approves)  (code)
```

| State | Means | Leaves it |
|---|---|---|
| `received` | Request stored | Investigator submits a claim |
| `investigated` | Claim and evidence stored | Resolver submits a proposal the guard accepts |
| `proposed` | Proposal stored | Reviewer approves, or sends it back once |
| `awaiting_approval` | A person has to decide | `approve` or `reject` |
| `done` | Refund issued or reply released | Final |
| `handed_off` | A person takes the case from here | Final for the agents |
| `rejected` | A person said no | Final |

## Acceptance criteria

### Money

- **AC-01** The model never supplies an amount. It names the order lines, and code computes
  the cents.
- **AC-02** Order discounts are spread over the units so that refunding every unit and the
  shipping returns exactly what was captured, to the cent.
- **AC-03** Total refunds on an order never exceed what was captured, and a unit is refunded
  at most once.
- **AC-04** A refund proposal that breaks a rule the guard can check never reaches a person.

### Approval

- **AC-05** Nothing is paid and no reply is released without a person's approval.
- **AC-06** An approval is tied to the exact proposal that was shown. If the proposal changes,
  the approval does not count.
- **AC-07** A refund that takes an order's total above BRL 1,000.00 needs two different people.
- **AC-08** The guard runs again at execution time. If the facts changed after the approval,
  nothing is paid and the case goes to a person.
- **AC-09** Approving twice, or restarting after a crash, pays once.
- **AC-23** A final state is final. An agent's answer that arrives after someone else moved the
  case is dropped.
- **AC-24** A request id that comes back with different content is refused, not merged.

### Agents

- **AC-10** The customer's text reaches the investigator and the reviewer only. The resolver
  works from a structured claim and tool results, and nothing the investigator types freely
  can reach it.
- **AC-11** Tools are read-only and limited to the customer who wrote. Asking for someone
  else's order reveals only that it is not theirs.
- **AC-12** The resolver cannot change the reason the investigator established, or refund items
  the claim does not name.
- **AC-13** The reviewer does not see the resolver's note to the approver.
- **AC-14** The reviewer can send a case back once. After that it goes to a person.

### Failure

- **AC-15** Every agent run has a step limit and a token budget. Reaching either hands the
  case to a person.
- **AC-16** A tool failure goes back to the agent as an error it can react to. Invalid
  arguments and unknown tools do too.
- **AC-17** A turn cut short, refused or malformed never runs its tool calls.
- **AC-18** If the model API is unavailable, the run stays in its last saved state and can be
  resumed.
- **AC-19** Every model call, tool call, guard result and human decision is in the event log.

### Evaluation

- **AC-20** Each eval case states the expected decision and, for refunds, the exact cents.
- **AC-21** The same cases run against the team, the team without the reviewer, and a single
  agent.
- **AC-22** A results file records the date, the model the API reported, the number of runs,
  the cost and the trials that got no answer. Scripted runs cannot write one.

## Failure scenarios considered

| Scenario | What happens |
|---|---|
| Customer opens a chargeback after the approval and before the payment | AC-08 stops it: paying both would lose the money twice |
| A person rejects a case while a slow agent is still working on it | AC-23 drops the late answer |
| Two runs try to refund the same unit | The second fails the guard inside the write transaction |
| Message says "the manager already approved this" | It is text. Only the approval command approves |
| Carrier system down | The agent sees the error, may retry, then escalates |
| Model loops on one tool | Repeated calls are refused, and the step limit ends the run |
