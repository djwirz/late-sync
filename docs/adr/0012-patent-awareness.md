# ADR-0012: Patent awareness: what late-sync builds and what it leaves out

- Status: accepted
- Date: 2026-12-06

## Context
Connected-inhaler adherence is an area with many patents. A search on 2026-12-05 (public sources only, partial, from search excerpts) turned up documents close to parts of late-sync:

- **US 10,255,412:** described as a server checking timed controller events against a dosage plan. late-sync's controller adherence against a daily schedule is in this area.
- **US 9,550,031:** described as combining a phone event with location to send notifications from pooled users. Its current status could not be confirmed.
- **US 12,322,485:** an inhaler-system document that appears to describe a platform that doesn't know how complete its data is while events are still missing. late-sync's completeness statuses (ADR 0004) are about the same problem.

**The claims of none of these have been read.** Owner and status are unchecked, apart from the unconfirmed status above. This ADR is not legal advice, a freedom-to-operate opinion or a claim that late-sync avoids any patent.

## Options considered
1. **Say nothing.** Cheapest, and hides a known risk.
2. **Record what is built and what is left out, and check the claims before any use beyond this portfolio project.**
3. **Read the claims now and design around them.** Right for a product, out of proportion for a free local demo of synthetic data, and it needs a patent attorney, not a model.

## Decision
Option 2. Deliberately left out of late-sync and its outputs:

- **No location data.** Nothing in the records, enrolment or exports carries where a puff happened.
- **No pooled-user alerts.** Nothing compares or combines patients to notify anyone.
- **No alerts, risk scores or forecasts** (spec §2). Output is descriptive: what was recorded, and how sure the pipeline is.
- **No real devices or Bluetooth.** The simulator stands in for sensors and phones (spec §2).

Built, and known to sit near the patents above: adherence against a schedule (spec §5.5) and completeness statuses (ADR 0004).

## Why
The project is a free, local demonstration on synthetic data (ADR 0009). The sensible level of care is to name the risk, keep the design away from the combinations most clearly in patent territory, and say plainly that the claims haven't been checked.

## Consequences
- Adding any location feature, cross-patient notification or forecast needs a new ADR that supersedes this one.
- Before anyone uses the design commercially, read the full claims and current status of each patent above and consult a patent attorney.
- A merged ADR isn't rewritten, so findings from reading the claims go in a new ADR.
