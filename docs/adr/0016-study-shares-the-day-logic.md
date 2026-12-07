# ADR-0016: The late-data study shares the worker's day logic, and may read the truth

- Status: accepted
- Date: 2026-12-07

## Context
The last backlog slice sweeps how often sensors sync and how late you look, and compares a naive adherence figure with the completeness-aware one against the simulator's truth. Running each scenario through Kafka and Postgres takes minutes, so a sweep needs to run in memory. The day logic was mostly pure already (`completeness`, `clocks`), but the glue that gathers a role's puffs and syncs and asks for every day lived inside `work._recompute_role`, mixed with SQL. The study also has to read the truth, which the pipeline must never do (invariant 6), and the checker's static scan fails any module outside a short list that imports the simulator.

## Options considered
1. **Copy the glue into the study.** Fast and touches nothing existing, but leaves two copies that can drift, so the study could stop describing the pipeline.
2. **Move the glue into one pure function that the worker and the study both call.** One small change to core code.
3. **Run every scenario through the real pipeline.** Exact, and too slow to sweep.

For the truth: add `study.py` to the scan's list of truth readers, or leave it off and have the scan fail.

## Decision
Option 2: `days.role_days(regimen, sensors)` holds the day logic, and `work._recompute_role` loads rows, calls it, and keeps the history writes. `study.py` is a checker-side tool and is added to `TRUTH_READERS` next to the simulator and the checker.

## Why
The study's aware figure is only worth showing if it is what the worker would store. Sharing the function makes that true by construction, and the existing integration tests exercise the same code through the worker.

## Consequences
- `work.py` changed shape but not behaviour; the unit tests and the integration tests (run with the stack up) must pass before merging.
- The invariant 6 scan now allows one more module to import the simulator. It still fails for the ingester, worker, archive, export and the rest. Adding a module to the list needs a reason in its own diff.
- The study uses pooled sums over seeds and invented settings, so it demonstrates a method, not a finding.
