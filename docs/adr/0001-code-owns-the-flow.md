# 1. Code owns the flow, agents own the judgment

Date: 2026-12-28. Status: accepted.

## Context

A refund always goes through the same stages: understand, decide, check, approve, pay. What
varies is the reading of the message and how the policy applies to it.

## Options

1. **One agent with every tool, payment included.** Least code. The model then decides whether
   the approval step happens at all.
2. **A supervisor agent that delegates to others.** Flexible, but the order of the stages
   becomes something the model can get wrong, and each delegation costs tokens.
3. **A state machine in code that calls an agent where judgment is needed.**

## Decision

Option 3. `desk.py` holds the states and the transitions. An agent can only submit a claim, a
proposal or a verdict. No agent has a tool that writes anything.

## Consequences

- The approval cannot be skipped by a persuasive message, because no model output leads to
  the payment without the `approve` command.
- Each step is saved, so a run can stop and resume.
- A new kind of request that does not fit these stages needs a code change. That is the price.
