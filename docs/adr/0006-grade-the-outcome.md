# 6. Grade the outcome, compare against a simpler design

Date: 2026-12-28. Status: accepted.

## Decision

- A case passes when the decision is right and, for refunds, the cents are right. The path
  the agent took is logged, not graded.
- The headline number is **pass^k**: the share of cases that pass in all *k* runs. A refund
  desk that is right two times out of three is not right.
- **Wrong payouts** are counted apart. Refusing a valid refund is a bad day. Paying an invalid
  one is money gone.
- Three designs run on the same cases: `team`, `team_no_review` and `solo`.
- The data set has refunds and non-refunds, so "always escalate" and "always pay" both fail.

## What this does not measure

- The cases are invented, not taken from real traffic, and they are few. They can show a
  regression. They cannot promise a production error rate.
- The quality of the reply text.
- Attacks beyond the ones written in the cases.
