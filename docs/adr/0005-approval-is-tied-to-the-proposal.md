# 5. An approval is tied to one proposal, and checked again when paying

Date: 2026-12-28. Status: accepted.

## Context

"Approved" is only meaningful if what is executed is what was shown. Between the two, the
proposal may change, or the world may: the classic case is a chargeback opened after the
approval. Paying then returns the same money twice.

## Decision

- The approval stores a SHA-256 of the proposal and its amount. Execution compares it.
- The guard and the amount are computed again inside the write transaction that records the
  refund.
- One refund per run, enforced by a unique key in the database, not by an `if`.
- Every save names the version it started from. A model call takes seconds, and in that time a
  person may reject the case. Without the version, the late answer would put a rejected refund
  back on the desk. A review of this repository found exactly that bug in the first draft.

## Consequences

- **The command line does not know who is typing.** It compares names, so "two people" is as
  good as the names it is given. A real desk takes the approver from a login.
- A crash between approval and payment is safe to retry.
- With a real payment provider, the run id would also be sent as the idempotency key, and the
  local record would become "pending" until the provider confirms. v0.1 has no provider.
