# 3. Split agents by what they may see

Date: 2026-12-28. Status: accepted. To be confirmed or reversed by the first measured eval.

## Context

Splitting an agent in three costs tokens and loses information at each handoff. Job titles
are not a reason to do it.

## Decision

The split follows trust:

| Agent | Sees the customer's text | Sees the policy | Can look things up |
|---|---|---|---|
| Investigator | yes | no | yes |
| Resolver | **no** | yes | no |
| Reviewer | yes | yes | no |

- The **investigator** turns free text into a claim made of fixed values: reason, order,
  lines, flags. It does not decide, so it does not get the policy.
- The **resolver** decides the money. It gets the claim and the raw tool results, recorded by
  code. Order numbers and product codes have to match a pattern and exist in the order that was
  looked up, and a malformed call is never recorded as evidence. An instruction hidden in the
  message has no path to the resolver except through those fixed values.
- The **reviewer** compares the original message with the proposal. It is not shown the
  resolver's note to the approver, so it cannot be convinced by it. It answers with fixed
  codes, so the text does not leak back to the resolver either.

This applies an idea described in
[Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837):
keep the model that decides away from untrusted text.

## Consequences

- A wrong reading by the investigator is invisible to the resolver. Only the reviewer can
  catch it. That is why the reviewer sees the message.
- The claim can still carry a lie: a customer who says an item arrived broken is believed,
  within the limits of the policy. The person who approves is the last check.
- The team is a hypothesis. The evals compare it with a single agent on the same cases, and
  if the single agent does as well for less money, this decision should be reversed.
