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

## Consequences

- A crash between approval and payment is safe to retry.
- With a real payment provider, the run id would also be sent as the idempotency key, and the
  local record would become "pending" until the provider confirms. v0.1 has no provider.
