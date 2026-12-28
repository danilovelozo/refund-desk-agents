# 4. The model picks the lines, code computes the money

Date: 2026-12-28. Status: accepted.

## Context

Refunding one item of a discounted order means splitting the discount. Rounding each item on
its own makes cents appear or disappear, and a language model doing arithmetic adds a second
source of error.

## Decision

- A proposal has no amount field. It names lines, whether shipping is included, or the
  duplicate payment.
- `money.py` spreads the discount over the units with the largest remainder method, in
  integer cents. Refunding everything returns exactly what was captured.
- The reply that announces a refund uses the placeholder `{amount}`, filled in by code. A
  pattern refuses the usual ways of typing an amount next to it. It is a net, not a proof: the
  reviewer and the approver read the final text.

## Consequences

- A wrong amount can only come from naming the wrong lines, which is easy for the reviewer
  and the approver to see.
- Two units of the same product can differ by one cent. Units are refunded in a fixed order,
  so the total is still exact.
