# late-sync: instructions for Claude

A Kafka pipeline for synthetic inhaler sensor events that arrive late, out of order or more than once, turned into controller and rescue adherence data that says how sure it is. The patients come from `synthetic-cohort`. Use they/them for Dan.

## Status
v1 is built (slices 0 to 7), and the post-v1 additions are done too: as-of FHIR export (ADR 0014), each sensor's last sync on its Device in the local zone (ADRs 0013, 0015), patent awareness (ADR 0012), sourced-or-invented simulator parameters (`docs/simulator-parameters.md`) and the late-data study (slice 8, ADR 0016). The pipeline: simulator with delivery faults, clock drift and resets, and a truth file, Kafka, ingester (idempotent, dead letters), Postgres, the adherence worker (day statuses, history), a Parquet archive with replay (invariant 5), FHIR export into HAPI, metrics and a dashboard, a one-command demo (`./demo.sh`) and a checker for invariants 1 to 4 and 6. `synthetic-cohort` v0.3.0 holds the inhalers (spec §11). New work from here is small and starts with a problem.

## How we work
- Pull requests only. Never push to `main`. Merged PRs are the project's record.
- Spec first, then one thin end-to-end slice per PR (spec §11). Start each slice in plan mode.
- **Problem first, and keep it small.** Add something only when an invariant or the finish line needs it.
- Every decision that would be expensive to reverse gets an ADR in `docs/adr/` (format: ADR 0001). Don't decide quietly in code.
- ADRs are written as `Accepted` in the PR that adds them, and merging is the acceptance. Never rewrite a merged ADR's decision. Add a new ADR that supersedes it.
- When the spec and the code disagree, stop and ask. If the decision changes, update the spec in the same PR.
- Built with Claude Code in the open: note real mistakes in PR descriptions.

## Constraints
- Never employer code, data or names beyond what's public. Synthetic data only.
- **Sensor and sync behaviour is invented or taken from public sources**, and each parameter says which. Nothing comes from memory of how any employer's product, patients or data behaved, including Dan's. If Dan offers such a detail, don't write it into the repo.
- Python 3.12 with uv, ruff, mypy (strict) and pytest.
- Free and local (ADR 0009). A few dollars a month of LLM API use is fine but nothing here needs it.
- Secrets never in the repo, logs or PR text.
- Not a medical device and gives no clinical advice. Say so wherever adherence numbers are shown.
- Numbers in docs: honest estimates in words, never false precision.

## Invariants (spec §7): never break these
1. **Counted once:** each puff the pipeline received is stored exactly once, however often it was sent.
2. **Nothing invented:** every stored puff exists in the simulator's truth.
3. **Never confidently wrong:** a day marked `confirmed` has exactly the true counts.
4. **Silence isn't zero:** a day with no proof of completeness is never reported as zero.
5. **Rebuildable:** replaying the records gives the same adherence tables.
6. **The pipeline never reads the truth file.** Only the checker does.

## Local differences
- This project is local only (ADR 0009): there is no deployed app to develop against, so run it locally.
